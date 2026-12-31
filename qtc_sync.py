"""Private QuickTagCloud mirror. Only the pinned public origin is contacted.
Daily jobs read metadata. Preview stages books. Only a confirmed apply publishes.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

import requests
from PIL import Image

ORIGIN = 'https://assets.quicktagcloud.com'
MB = 1024 * 1024
ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
IMAGE = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9._-]{0,210}\.(png|webp|jpg|jpeg)', re.I)
RELEASE = re.compile(r'r-[a-f0-9]{12,64}')


def require(ok, msg='法典数据格式不兼容，已停止'):
    if not ok:
        raise ValueError(msg)


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path, default=None):
    return json.loads(path.read_bytes()) if path.is_file() else default


def atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('xb') as fp:
            fp.write(raw)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def path_in(root, rel):
    path = root / rel
    require(not Path(rel).is_absolute() and '..' not in Path(rel).parts and
            path.resolve().is_relative_to(root.resolve()) and not path.is_reserved(), '法典路径无效')
    return path


def image_path(rel,rev):
    d,f = rel.split('/')
    require(ID.fullmatch(d) and IMAGE.fullmatch(f))
    return '/images/'+rel+'?v='+sha(encode(rev))[:16]


def get(path, limit, progress=None):
    # No cookies, credentials, user-defined origins, or off-site redirects.
    for attempt in range(2):
        try:
            with requests.get(ORIGIN + path, timeout=(8, 24), allow_redirects=False,
                              headers={'Cache-Control':'no-cache'}, stream=True) as res:
                if res.status_code >= 500:
                    res.raise_for_status()
                require(res.status_code == 200, '法典服务器返回 HTTP ' + str(res.status_code))
                out = bytearray()
                for chunk in res.iter_content(128 * 1024):
                    out.extend(chunk)
                    if progress:
                        progress(len(chunk))
                    require(len(out) <= limit, '下载超过文件大小限制')
                return bytes(out)
        except requests.RequestException:
            if attempt:
                raise ValueError('无法连接 QuickTagCloud，请检查网络后重试') from None
            time.sleep(1)


def books(data):
    require(isinstance(data, list) and 0 < len(data) <= 500, '法典目录格式异常')
    result = {}
    for book in data:
        k = book['id']
        require(ID.fullmatch(k) and not Path(k).is_reserved() and
                k.lower() not in ('codexes','updates','media','about','artist_index','artist_strings','artist_styles','strings','strings_index'))
        require(all(ID.fullmatch(a) and not Path(a).is_reserved() for a in book.get('aliases', [])))
        result[k] = book
    require(len({k.lower() for k in result}) == len(data), '发现重复典籍 ID')
    return result


def entries(obj, k):
    require(obj.get('id') == k and isinstance(obj.get('entries'), list))
    rows = {}
    for row in obj['entries']:
        uid = row['id']
        require(isinstance(uid, str) and uid and uid not in rows, '词条 ID 为空或重复')
        rows[uid] = row
    return rows


def pics(book, row, extra=True):
    names = [row.get('image')]
    if extra:
        names.extend(im.get('path') for im in row.get('images') or [] if isinstance(im, dict))
    for name in dict.fromkeys(names):
        if not name:
            continue
        require(IMAGE.fullmatch(name) and not Path(name).is_reserved(), '法典图片名称不受支持')
        group = next((a for a in sorted(book.get('aliases', []), key=len, reverse=True)
                      if name.startswith((a + '-', a + '_'))), book['id'])
        yield group + '/' + name


def verify_image(raw):
    with Image.open(io.BytesIO(raw)) as image:
        require(image.format in ('JPEG','PNG','WEBP') and image.width * image.height <= 32_000_000)
        image.verify()
    with Image.open(io.BytesIO(raw)) as image:
        image.load()


class Paused(Exception):
    pass


def _disk_free(path: Path) -> int | None:
    cur = Path(path)
    for _ in range(32):
        if cur.exists():
            try:
                return int(shutil.disk_usage(cur).free)
            except OSError:
                return None
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return None


class Sync:
    def __init__(self, data, images, index_lock, home=None, *, default_data=None, legacy_images=None):
        self.index_lock = index_lock
        self.root = Path(home) if home is not None else Path(data).parent / 'quicktagcloud-sync'
        self.default_data = Path(default_data or (self.root.parent / 'quicktagcloud' if home else data)).resolve()
        self.legacy_images = Path(legacy_images or images).resolve()
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.busy = ''
        self.progress = {}
        self.task = None
        self.worker = None
        self._bind_paths(data, images)
        if self.journal.exists():
            with self.exclusive():
                self.recover()

    def _bind_paths(self, data, images, *, switching=False, persist=None):
        # Preserve the original installation's layout. Merge bases, staged files
        # and rollback snapshots must never be shared by distinct libraries.
        data, images = Path(data).resolve(), Path(images).resolve()
        home = self.root
        if data != self.default_data:
            home = home / 'libraries' / sha(os.fsencode(os.path.normcase(data)))
        state_file = home / 'status.json'
        status = read(state_file, {})
        previous = status
        if switching or (status and Path(status.get('imagesDir', self.legacy_images)) != images):
            require(not (home / 'transaction.json').exists(), '该目录有未完成的更新，请先恢复原安装目录')
            status = dict(imagesDir=str(images), plan=None, scanToken=None, missing=None,
                          history=status.get('history', []), error='',
                          message='安装目录已更新，可点击「检查更新」核对当前目录')
            if switching:
                atomic(state_file, encode(status))
        if persist:
            try:
                persist()
            except Exception:
                # An image-only switch can share the active status file.
                atomic(state_file, encode(previous))
                raise
        self.data, self.images, self.home = data, images, home
        self.media = images / '.qtc-sync'
        self.state_file = state_file
        self.installed = home / 'installed.json'
        self.journal = home / 'transaction.json'
        self.status = status
        self.__dict__.pop('_samples', None)
        self._volumes = self.transfer = None

    def set_paths(self, data, images, *, persist=None):
        with self.index_lock, self.lock:
            require(not self.busy, '请先暂停或等待当前法典任务完成再修改目录')
            if (self.data, self.images) == (Path(data).resolve(), Path(images).resolve()):
                if persist:
                    persist()
                return
            with self.exclusive():
                require(not self.journal.exists(), '存在未完成的更新，请先恢复当前法典')
                self._bind_paths(data, images, switching=True, persist=persist)

    def _installed_state(self):
        with self.lock:
            if not (self.data / 'codexes.json').is_file():
                return {}
            state = read(self.installed, {})
            if Path(state.get('imagesDir', self.legacy_images)) != self.images:
                # Book hashes are still valid, but the media snapshots belong elsewhere.
                state.pop('backup', None)
                state.pop('pending', None)
            return state

    @contextlib.contextmanager
    def exclusive(self):
        self.root.mkdir(exist_ok=True, parents=True)
        with (self.root / 'sync.lock').open('a+b') as f:
            locked = False
            try:
                if os.name == 'nt':
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except OSError:
                raise ValueError('已有法典更新任务运行中') from None
            try:
                yield
            finally:
                if locked:
                    with contextlib.suppress(OSError):
                        if os.name == 'nt':
                            import msvcrt
                            f.seek(0)
                            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(f, fcntl.LOCK_UN)

    def save(self, **kw):
        with self.lock:
            state = {**self.status, **kw, 'imagesDir':str(self.images)}
            atomic(self.state_file, encode(state))
            self.status = state

    def report(self, text, done=0, total=0):
        self.progress = dict(text=text, done=done, total=total)
        if self.cancel.is_set():
            raise Paused()

    def _queue(self, kind):
        plan = self.status.get('plan') or {}
        if kind == 'repair':
            token = self.status.get('scanToken')
            if token and self.status.get('missing'):
                scan = read(self.home/'scan.json', {})
                if scan.get('token') == token:
                    return token, scan['todo']
        elif kind == 'apply' and plan.get('ready'):
            return plan['token'], read(self.home/'stage'/plan['token']/'plan.json', {}).get('images', {})
        return None, {}

    def _unit(self, rel):
        # Sample local files of the same format and collection without reading image data.
        group, name = rel.split('/')
        require(ID.fullmatch(group) and IMAGE.fullmatch(name))
        suffix = Path(name).suffix.lower()
        cache = self.__dict__.setdefault('_samples', {})
        if group not in cache:
            sizes = {}
            try:
                with os.scandir(path_in(self.images,group)) as files:
                    for index, f in enumerate(files):
                        if index >= 600:
                            break
                        if f.is_file() and IMAGE.fullmatch(f.name):
                            n = f.stat().st_size
                            if 0 < n <= 32*MB:
                                sizes.setdefault(Path(f.name).suffix.lower(), []).append(n)
            except OSError:
                pass
            cache[group] = {ext:sum(values)//len(values) for ext,values in sizes.items()}
        return cache[group].get(suffix, MB if suffix=='.png' else 200*1024)

    def _picture_sizes(self, kind, queue, token):
        header = read(self.home/('lengths-'+kind+'.json'), {})
        known = header.get('lengths',{}) if header.get('token')==token else {}
        sizes = {}
        cached = unavailable = estimates = 0
        for rel,rev in queue.items():
            key = sha(encode([rel,rev]))
            fp = self.media/'stage'/key
            if fp.is_file() and fp.stat().st_size:
                cached += 1
            elif known.get(key)==-1:
                unavailable += 1
                sizes[rel]=0
            elif known.get(key,0)>0:
                sizes[rel] = known[key]
            else:
                estimates += 1
                sizes[rel] = self._unit(rel)
        return dict(bytes=sum(sizes.values()), estimated=estimates, cached=cached,
                    unavailable=unavailable, count=len(sizes)-unavailable), sizes

    def _book_sizes(self):
        plan = self.status.get('plan') or {}
        if not plan or plan.get('ready'):
            return {}
        release = read(self.home/'release.json', {})
        sizes = {}
        for item in plan['files']:
            name = item['name']
            info = release.get('files',{}).get(name, {})
            digest = info.get('sha256','')
            fp = self.home/'objects'/digest
            if not (fp.is_file() and fp.stat().st_size==item['size'] and sha(fp.read_bytes())==digest):
                sizes[name] = item['size']
        return sizes

    def volumes(self):
        # Status is polled once a second. Recompute only after a job or token change.
        if getattr(self,'_volumes',None) is None:
            out = {}
            for kind in ('apply','repair'):
                token, queue = self._queue(kind)
                if queue:
                    out[kind] = self._picture_sizes(kind,queue,token)[0]
            book_sizes = self._book_sizes()
            out['preview'] = dict(bytes=sum(book_sizes.values()),files=book_sizes)
            self._volumes = out
        return self._volumes

    def measure(self, kind):
        token, queue = self._queue(kind)
        require(queue, '请先扫描或比对')
        path = self.home/('lengths-'+kind+'.json')
        previous = read(path,{})
        lengths = previous.get('lengths',{}) if previous.get('token')==token else {}
        # Positive lengths are keyed by asset revision. Recheck 404s on demand.
        errors = 0
        paused = False
        resume = previous.get('token')==token and previous.get('paused')
        try:
            with requests.Session() as client:
                for i,(rel,rev) in enumerate(queue.items()):
                    self.report('核对文件大小，不下载图片',i,len(queue))
                    key = sha(encode([rel,rev]))
                    if lengths.get(key,0)>0 or (resume and key in lengths) or (self.media/'stage'/key).is_file():
                        continue
                    lengths.pop(key,None)
                    try:
                        with client.head(ORIGIN+image_path(rel,rev),timeout=(5,8),
                                         allow_redirects=False,headers={'Accept-Encoding':'identity'}) as result:
                            n = int(result.headers.get('Content-Length') or 0)
                            if result.status_code in (404,410):
                                lengths[key] = -1
                            elif result.status_code==200 and 0<n<=32*MB:
                                lengths[key] = n
                            elif result.status_code in (403,405,429):
                                break
                            else:
                                errors += 1
                            if key in lengths:
                                errors = 0
                    except (requests.RequestException,ValueError):
                        errors += 1
                    if errors>=3:
                        break
                    self.cancel.wait(.16)
        except Paused:
            paused = True
            raise
        finally:
            atomic(path,encode(dict(token=token,lengths=lengths,paused=paused)))
        self.save(message='已核对大小，未返回文件大小的图片仍按同类估算' if errors or len(lengths)<len(queue) else '文件大小已核对')

    def _begin(self, total, estimated=False):
        self._remaining = total
        self._received = 0
        self.transfer = dict(received=0,remaining=total,estimated=bool(estimated))

    def _download(self, path, limit, budget):
        def progress(n):
            self._received += n
            self.transfer = {**self.transfer,'received':self._received,
                             'remaining':max(0,self._remaining-(self._received-before))}
        before = self._received
        try:
            raw = get(path,limit,progress)
            if before==self._received:
                progress(len(raw))
            return raw
        finally:
            self._remaining = max(0,self._remaining-budget)
            self.transfer = {**self.transfer,'remaining':self._remaining}

    def view(self):
        with self.lock:
            state = self._installed_state()
            has_books = (self.data / 'codexes.json').is_file()
            return dict(ok=True, **{k:v for k,v in self.status.items() if k!='imagesDir'}, busy=self.busy, progress=self.progress,
                        volumes=self.volumes(), transfer=getattr(self,'transfer',None),
                        hasBooks=has_books,
                        installed=state.get('release') if has_books else None,
                        localDate=state.get('date') if has_books else None,
                        recentCount=state.get('recentCount', 0) if has_books else 0,
                        version=state.get('id','') if has_books else '',
                        rollback=bool(state.get('backup')) if has_books else False,
                        pending=len(state.get('pending',{})) if has_books else 0,
                        diskFree=dict(data=_disk_free(self.data), images=_disk_free(self.images)))

    def recent(self):
        return {k:set(ids) for k,ids in self._installed_state().get('recent',{}).items()}

    def start(self, body):
        action = body.get('action')
        with self.lock:
            if action == 'pause' and self.busy:
                self.cancel.set()
                return self.view()
            if self.busy:
                return dict(ok=False,error='已有任务在运行')
            if action not in ('check','preview','apply','scan','repair','rollback','measure'):
                return dict(ok=False,error='未知的法典操作')
            if action=='repair' and not self.status.get('missing'):
                return dict(ok=False,error='请先扫描缺图')
            if action=='rollback' and not self._installed_state().get('backup'):
                return dict(ok=False,error='没有可回退的备份')
            if action=='measure':
                if body.get('kind') not in ('apply','repair'):
                    return dict(ok=False,error='请选择要核对的图片')
                token,queue=self._queue(body['kind'])
                if not queue or token!=body.get('token'):
                    return dict(ok=False,error='图片清单已变化，请刷新')
            if action in ('apply','rollback','repair','preview'):
                key = (self.status.get('plan') or {}).get('token') if action in ('preview','apply') else (
                    self._installed_state().get('id') if action=='rollback' else self.status.get('scanToken'))
                if not key or key != body.get('token'):
                    return dict(ok=False,error='更新信息已变化，请刷新后重试')
            self.volumes()
            self.transfer = None
            self.busy = action
            self.progress = {'text':'准备中…'}
            self.cancel.clear()
            self.worker = threading.Thread(target=self.run,args=(action,dict(body)),daemon=True,name='qtc-'+action)
            self.worker.start()
            return self.view()

    def run(self, action, body):
        try:
            with self.exclusive():
                if self.journal.exists():
                    self.recover()
                self.save(error='', message='', attempt=time.time() if action=='check' else self.status.get('attempt',0))
                if action=='check':
                    self.check()
                elif action=='measure':
                    self.measure(body['kind'])
                elif action=='preview':
                    self._books_left = self._book_sizes()
                    self._begin(sum(self._books_left.values()))
                    self.preview()
                elif action=='apply':
                    self.apply(body.get('images') is True)
                elif action=='scan':
                    self.scan()
                elif action=='repair':
                    self.repair()
                elif action=='rollback':
                    self.rollback()
        except Paused:
            self.save(message='已暂停，重新点击可沿用已核对或下载的文件')
        except Exception as e:
            with self.lock:
                reason = str(e)[:160] if isinstance(e,ValueError) else '更新失败，请检查磁盘和数据格式（'+type(e).__name__+'）'
                self.status.update(error=reason)
                with contextlib.suppress(OSError):
                    self.save()
        finally:
            with self.lock:
                self._volumes = None
                self.busy = ''
                self.progress = {}

    async def daily(self):
        while True:
            try:
                if not self.busy and self.data.is_dir() and time.time()-self.status.get('attempt',0) >= 86400:
                    await asyncio.to_thread(self.start, {'action':'check'})
            except Exception:
                pass
            await asyncio.sleep(300)

    def schedule(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.daily())

    async def stop(self):
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        self.cancel.set()
        if self.worker:
            await asyncio.to_thread(self.worker.join, 35)

    def cached(self, release, files, name):
        require(RELEASE.fullmatch(release) and re.fullmatch(r'[A-Za-z0-9_-]+\.json', name))
        item = files[name]
        digest, size = item['sha256'], item['size']
        require(re.fullmatch('[a-f0-9]{64}',digest) and 0 < size <= 160 * MB)
        path = self.home / 'objects' / digest
        for source in (path, self.data/name):
            if source.is_file() and source.stat().st_size == size:
                raw = source.read_bytes()
                if sha(raw) == digest:
                    if source != path:
                        atomic(path,raw)
                    return raw
        url = '/data/releases/'+release+'/'+name
        if self.busy=='preview':
            raw = self._download(url,size,self._books_left.pop(name,0))
        else:
            raw = get(url,size)
        require(len(raw)==size and sha(raw)==digest,'文件校验失败：'+name)
        atomic(path,raw)
        return raw

    def check(self):
        self.report('检查线上版本…')
        ptr = json.loads(get('/data/current.json', 32*1024))
        rel = ptr['release']
        require(RELEASE.fullmatch(rel) and ptr['manifest']=='releases/'+rel+'/manifest.json')
        current = self._installed_state()
        # 同一版本也可能被手动编辑或截断。自定义合并结果与上游的哈希可以不同。
        fingerprints = current.get('hashes', {})
        saved = current.get('localHashes', {})
        def intact(name, digest):
            if not re.fullmatch(r'[A-Za-z0-9_-]+[.]json', name) or not re.fullmatch('[a-f0-9]{64}', digest):
                return False
            fp = self.data/name
            return (fp.is_file() and sha(fp.read_bytes()) == saved.get(name, digest)
                    and (self.home/'objects'/digest).is_file())

        if (rel == current.get('release') and 'codexes.json' in fingerprints and
                all(intact(name, digest) for name, digest in fingerprints.items())):
            self.save(checked=time.time(),plan=None,message='当前已是最新版本')
            return
        manifest = json.loads(get('/data/'+ptr['manifest'],5*MB))
        require(manifest['release']==rel and manifest['contentHash']==ptr['contentHash'])
        files = manifest['files']
        remote = books(json.loads(self.cached(rel,files,'codexes.json')))
        try:
            local = books(read(self.data/'codexes.json')) if (self.data/'codexes.json').exists() else {}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ValueError('本地 codexes.json 损坏，请备份后移出词条目录再检查更新') from exc
        names = [k+'.json' for k in remote]+['codexes.json','updates.json']
        changes = []
        for i,name in enumerate(names):
            self.report('核对典籍清单',i,len(names))
            require(name in files, '线上清单不完整：'+name)
            info = files[name]
            require(0 < info['size'] <= 160*MB and re.fullmatch('[a-f0-9]{64}',info['sha256']))
            fp = self.data/name
            if fingerprints.get(name)==info['sha256'] and intact(name, info['sha256']):
                continue
            raw = fp.read_bytes() if fp.is_file() else None
            if raw is not None and sha(raw)==info['sha256']:
                self.cached(rel,files,name)
                continue
            k=name[:-5]
            if raw is not None and k in remote:
                try:
                    entries(json.loads(raw), k)
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    raise ValueError(f'本地 {name} 损坏，请备份后移出词条目录再检查更新') from exc
            changes.append(dict(name=name,title=remote[k]['title'] if k in remote else
                                ('典籍目录' if k=='codexes' else '更新记录'),size=info['size'],
                                new=k in remote and k not in local))
        hashes = {n:files[n]['sha256'] for n in names}
        summary = dict(release=rel,date=ptr['publishedAt'],hashes=hashes)
        if not changes:
            local_hashes = {n:sha((self.data/n).read_bytes()) for n in names}
            atomic(self.installed,encode({**current,**summary,'localHashes':local_hashes}))
            self.save(checked=time.time(),plan=None,message='当前已是最新版本')
            return
        previous=self.status.get('plan') or {}
        if previous.get('ready') and previous.get('release')==rel and previous['files']==changes:
            stage=self.home/'stage'/previous['token']
            diff=read(stage/'plan.json',{})
            if diff and all((sha((self.data/n).read_bytes()) if (self.data/n).exists() else None)==v
                            for n,v in diff['sources'].items()) and all(
                (stage/n).exists() and sha((stage/n).read_bytes())==v for n,v in diff['staged'].items()
            ):
                self.save(checked=time.time(),message='已核对版本，之前的比对仍然有效')
                return
        token = uuid.uuid4().hex
        plan = dict(token=token,release=rel,date=ptr['publishedAt'],files=changes,
                    size=sum(x['size'] for x in changes),newBooks=sum(x['new'] for x in changes),
                    freshInstall=not bool(local))
        atomic(self.home/'release.json',encode(dict(**summary,token=token,files={n:files[n] for n in names})))
        if not local:
            msg = f'首次安装：发现线上法典（共 {len(remote)} 本），点击「下载并校验词条」继续'
        elif rel == current.get('release'):
            msg = '本地文件与上次安装时不同，可查看差异并补回缺失词条'
        else:
            msg = '发现新版本，可查看变更明细'
        self.save(checked=time.time(),plan=plan,message=msg)

    def preview(self):
        plan = self.status['plan']
        release = read(self.home/'release.json')
        require(release['token']==plan['token'])
        old = self._installed_state()
        stage = self.home/'stage'/plan['token']
        def fetch(name):
            return self.cached(release['release'],release['files'],name)
        raw_local = read(self.data/'codexes.json')
        local = books(raw_local) if raw_local is not None else {}
        catalog = books(json.loads(fetch('codexes.json')))
        # Keep metadata for local-only records from earlier merges, too.
        changed={item['name'] for item in plan['files']}
        merged = dict(catalog)
        for k in local.keys() & catalog.keys():
            if k+'.json' not in changed and local[k].get('entryCount')!=catalog[k].get('entryCount'):
                merged[k]=dict(catalog[k],entryCount=local[k].get('entryCount',0),
                               imagedCount=local[k].get('imagedCount',0))
        merged.update({k:v for k,v in local.items() if k not in catalog})
        recent, images, sources, details = {}, {}, {}, []
        counts = dict(added=0,changed=0,kept=0,conflicts=0)
        for i,item in enumerate(plan['files']):
            name = item['name']
            self.report('比对 '+item['title'], i,len(plan['files']))
            if name in ('codexes.json','updates.json'):
                continue
            k=name[:-5]
            remote=json.loads(fetch(name))
            new=entries(remote,k)
            require(len(new)==int(catalog[k]['entryCount']), '目录和词条数量不符：'+name)
            target=self.data/name
            raw=target.read_bytes() if target.exists() else None
            sources[name]=sha(raw) if raw is not None else None
            before=entries(json.loads(raw),k) if raw is not None else {}
            original=before
            base=old.get('hashes',{}).get(name)
            if base and raw is not None and base!=sources[name]:
                obj=(self.home/'objects'/base).read_bytes()
                require(sha(obj)==base, '旧版基准损坏，请先恢复备份')
                original=entries(json.loads(obj),k)
            added,changed,conflicts = [],0,0
            for uid,row in new.items():
                prev=before.get(uid)
                if prev==row:
                    continue
                if prev is not None and prev!=original.get(uid):
                    new[uid]=prev
                    conflicts+=1
                    continue
                if prev is None:
                    added.append(uid)
                else:
                    changed+=1
                known=set(pics(local.get(k,catalog[k]),prev)) if prev else set()
                for path in pics(catalog[k],row):
                    if path not in known or (prev or {}).get('assetRev')!=row.get('assetRev'):
                        images[path]=str(row.get('assetRev') or release['release'])
            kept=0
            for uid,prev in before.items():
                if uid not in new:
                    new[uid]=prev
                    kept+=1
            if kept or conflicts:
                remote['entries']=list(new.values())
                remote['entryCount']=len(new)
                remote['imagedCount']=sum(bool(x.get('image')) for x in new.values())
                merged[k]=dict(catalog[k],entryCount=len(new),imagedCount=remote['imagedCount'],
                               aliases=sorted(set(catalog[k].get('aliases',[])+local.get(k,{}).get('aliases',[]))))
                output=encode(remote)
            else:
                output=fetch(name)
            atomic(stage/name,output)
            stats=dict(added=len(added),changed=changed,kept=kept,conflicts=conflicts)
            for key,val in stats.items():
                counts[key]+=val
            details.append(dict(title=item['title'],**stats))
            if added:
                recent[k]=added
        for name in ('codexes.json','updates.json'):
            fp=self.data/name
            sources[name]=sha(fp.read_bytes()) if fp.exists() else None
            raw=fetch(name)
            if name=='codexes.json' and merged!=catalog:
                raw=encode(list(merged.values()))
            json.loads(raw)
            atomic(stage/name,raw)
        self.report('核对暂存数据')
        staged={n:sha((stage/n).read_bytes()) for n in sources}
        atomic(stage/'plan.json',encode(dict(images=images,recent=recent,staged=staged,sources=sources)))
        self.save(plan={**plan,**counts,'images':len(images),'details':details,'ready':True},
                  message='比对完成，确认后才会写入法典')

    def scan(self):
        installed=self._installed_state()
        todo=dict(installed.get('pending',{}))
        raw_catalog=read(self.data/'codexes.json')
        require(raw_catalog is not None, '当前目录尚未下载法典词条，请先点击「检查更新」下载法典')
        catalog=books(raw_catalog)
        existing={}
        total=0
        for i,(k,b) in enumerate(catalog.items()):
            self.report('扫描主图 · '+b['title'],i,len(catalog))
            book_data=read(self.data/(k+'.json'))
            if not book_data:
                continue
            for row in entries(book_data,k).values():
                for rel in pics(b,row,False):
                    d,f=rel.split('/')
                    if d not in existing:
                        path=path_in(self.images,d)
                        existing[d]={e.name for e in os.scandir(path) if e.is_file() and e.stat().st_size} if path.is_dir() else set()
                    total+=1
                    if f not in existing[d]:
                        todo.setdefault(rel,str(row.get('assetRev') or 'missing'))
        self.save_scan(todo, '已扫描 '+str(total)+' 张主图，待补 '+str(len(todo))+' 张')

    def save_scan(self,todo,msg,*,token=None):
        token=token or uuid.uuid4().hex
        atomic(self.home/'scan.json',encode({'token':token,'todo':todo}))
        self.save(scanToken=token,missing=len(todo),message=msg)

    def pictures(self,queue):
        ok,failed={},{}
        token = (self.status['plan']['token'] if self.busy=='apply' and self.status.get('plan')
                 else self.status['scanToken'])
        volume, budgets = self._picture_sizes(self.busy,queue,token)
        self._begin(volume['bytes'],volume['estimated'])
        if queue:
            anchor = self.images.anchor
            if anchor:
                require(Path(anchor).exists(), '图片目录所在磁盘未连接（' + anchor + '），请连接磁盘或在上方修改安装目录')
            try:
                self.images.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise ValueError('无法创建图片目录：' + str(self.images) + '，请检查权限或修改安装目录') from None
        for i,(rel,rev) in enumerate(queue.items()):
            self.report('下载配图 · 失败 '+str(len(failed))+' 张',i,len(queue))
            d,f=rel.split('/')
            require(ID.fullmatch(d) and IMAGE.fullmatch(f) and not Path(d).is_reserved() and not Path(f).is_reserved())
            if budgets.get(rel)==0:  # Confirmed 404/410. Keep it queued for a later retry.
                failed[rel]=rev
                continue
            name=sha(encode([rel,rev]))
            fp=self.media/'stage'/name
            if fp.is_file():
                try:
                    verify_image(fp.read_bytes())
                except Exception:
                    fp.unlink()
            if not fp.is_file():
                try:
                    raw=self._download(image_path(rel,rev),32*MB,budgets.get(rel,0))
                    verify_image(raw)
                except (ValueError,OSError,Image.DecompressionBombError,SyntaxError):
                    failed[rel]=rev
                    continue
                atomic(fp,raw)
                time.sleep(.12)
            ok[rel]=name
        return ok,failed

    def apply(self,with_images):
        plan=self.status['plan']
        release=read(self.home/'release.json')
        require(plan.get('ready') and plan['token']==release['token'],'请先查看差异')
        stage=self.home/'stage'/plan['token']
        diff=read(stage/'plan.json')
        # 首装先提交已校验的词条。可选配图即使暂停、断网或磁盘不足，词条仍可使用。
        first = not (self.data/'codexes.json').is_file()
        done,failed=self.pictures(diff['images']) if with_images and not first else ({},diff['images'])
        old=self._installed_state()
        pending={**old.get('pending',{}),**failed}
        for rel in done:
            pending.pop(rel,None)
        new=dict(release=release['release'],date=release['date'],hashes=release['hashes'],
                 localHashes={**old.get('localHashes',{}),**diff['staged']},
                 recent=diff['recent'],recentCount=plan['added'],pending=pending)
        for name,digest in diff['sources'].items():
            fp=self.data/name
            require((sha(fp.read_bytes()) if fp.exists() else None)==digest,'本地内容已变化，请重新比对')
            require(sha((stage/name).read_bytes())==diff['staged'][name],'暂存数据损坏，请重新检查')
        msg=f"已更新 · 新增 {plan['added']} 条，修改 {plan['changed']} 条，下载 {len(done)} 张配图"
        if pending:
            msg+=f'，{len(pending)} 张待补'
        self.publish({n:stage/n for n in diff['sources']},done,new,msg)
        if first and with_images and pending:
            self.save_scan(pending, '词条已安装，可开始检索和抽卡，正在补齐可选配图', token=plan['token'])
            self.repair()

    def repair(self):
        scan=read(self.home/'scan.json')
        require(scan['token']==self.status['scanToken'])
        done,failed=self.pictures(scan['todo'])
        old=self._installed_state()
        msg=f'已补齐 {len(done)} 张，{len(failed)} 张未下载成功'
        if done:
            # Keep the previous book rollback point. Save replaced files from
            # deferred media downloads in that same snapshot.
            self.publish({},done,{**old,'pending':failed},msg,repair=True)
        if done:
            self.save_scan(failed,msg)
        else:
            self.save(message=msg)

    def paths(self, key):
        return {'book':self.data,'image':self.images,'state':self.home}[key]

    def snapshot(self,tx,kind,name):
        root=self.media if kind=='image' else self.home
        return path_in(root/'backups'/tx/kind,name)

    def recover(self):
        journal=read(self.journal)
        if not journal:
            return
        require(Path(journal.get('imagesDir', self.legacy_images)) == self.images,
                '未完成的更新属于另一配图目录，请恢复原目录后重试')
        with self.index_lock:
            for kind,name,had in reversed(journal['items']):
                target=path_in(self.paths(kind),name)
                if had:
                    atomic(target,self.snapshot(journal['id'],kind,name).read_bytes())
                elif kind!='image':
                    target.unlink(missing_ok=True)
            self.journal.unlink()

    def publish(self,files,images,new,msg,*,repair=False,rollback=False):
        self.report('准备本地备份')
        tx=uuid.uuid4().hex
        sources=[('book',n,p) for n,p in files.items()]
        sources.extend(('image',n,self.media/'stage'/p) for n,p in images.items())
        saved=[]
        for i,(kind,name,src) in enumerate(sources+[('state','installed.json',None)]):
            if not i%50:
                self.report('备份变更文件',i,len(sources)+1)
            dest=path_in(self.paths(kind),name)
            had=dest.is_file()
            if had:
                atomic(self.snapshot(tx,kind,name),dest.read_bytes())
            saved.append([kind,name,had])
        old=self._installed_state()
        backup=old.get('backup') if repair else (None if rollback else tx)
        if repair and backup:
            prior=read(self.home/'backups'/backup/'files.json', [])
            if not isinstance(prior, list):
                prior = []
            known={(k,n) for k,n,_ in prior}
            for k,n,had in saved:
                if k=='image' and had and (k,n) not in known:
                    atomic(self.snapshot(backup,k,n),self.snapshot(tx,k,n).read_bytes())
                    prior.append([k,n,True])
            atomic(self.home/'backups'/backup/'files.json',encode(prior))
        atomic(self.home/'backups'/tx/'files.json',encode(saved))
        self.report('正在应用更新，请勿关闭服务')
        atomic(self.journal,encode(dict(id=tx,items=saved,imagesDir=str(self.images))))
        try:
            # Stage on the image volume and swap outside the book lock.
            for kind,name,src in sources:
                if kind=='image':
                    dst=path_in(self.images,name)
                    dst.parent.mkdir(exist_ok=True,parents=True)
                    os.replace(src,dst)
            with self.index_lock:
                for name,src in files.items():
                    dst=path_in(self.data,name)
                    if src is None:
                        dst.unlink(missing_ok=True)
                    else:
                        atomic(dst,src.read_bytes())
                atomic(self.installed,encode({**new,'id':tx,'backup':backup,'imagesDir':str(self.images)}))
                self.journal.unlink()
        except Exception:
            self.recover()
            raise
        history=[dict(time=time.time(),message=msg)]+self.status.get('history',[])[:19]
        extra={} if repair else dict(plan=None,scanToken=None,missing=None)
        if getattr(self,'transfer',None):
            history[0]['bytes'] = self.transfer['received']
        self.save(message=msg,history=history,**extra)
        # Staged JSON is reproducible. Keep verified upstream objects needed for
        # three-way merges and for the last rollback point.
        keep=set(new.get('hashes',{}).values()) | set(old.get('hashes',{}).values())
        if files and not repair:
            for path in (self.home/'objects').glob('*'):
                if re.fullmatch('[a-f0-9]{64}',path.name) and path.name not in keep:
                    with contextlib.suppress(OSError):
                        path.unlink()
            for folder in (self.home/'stage').glob('*'):
                if re.fullmatch('[a-f0-9]{32}',folder.name):
                    for path in folder.glob('*.json'):
                        with contextlib.suppress(OSError):
                            path.unlink()
                    with contextlib.suppress(OSError):
                        folder.rmdir()

    def rollback(self):
        backup=self._installed_state().get('backup')
        require(backup and re.fullmatch('[a-f0-9]{32}',backup))
        items=read(self.home/'backups'/backup/'files.json')
        require(isinstance(items, list) and items, '回退备份索引损坏或缺失')
        files,images={},{}
        for kind,name,had in items:
            src=self.snapshot(backup,kind,name)
            if kind=='book':
                files[name]=src if had else None
            elif kind=='image' and had:
                key=uuid.uuid4().hex
                atomic(self.media/'stage'/key,src.read_bytes())
                images[name]=key
        old=read(self.snapshot(backup,'state','installed.json'),{})
        if Path(old.get('imagesDir', self.legacy_images)) != self.images:
            old.pop('pending', None)
        self.publish(files,images,old,'已恢复更新前的法典和被替换的配图',rollback=True)
        self.save(attempt=0,checked=None)
