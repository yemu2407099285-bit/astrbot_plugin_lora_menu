
import guardFS from 'node:fs';
import guardPath from 'node:path';
import {randomUUID as nonce} from 'node:crypto';

function atomic(file, data, encoding) {
  const tmp = file + '.' + nonce() + '.tmp';
  try {
    guardFS.writeFileSync(tmp, data, encoding);
    guardFS.renameSync(tmp, file);
  } finally { guardFS.rmSync(tmp, {force:true}); }
}

function childPath(root, name) {
  const parts = String(name || '').split(/[\\/]/);
  const rootAbs = guardPath.resolve(root);
  let rootReal = rootAbs;
  try { rootReal = guardFS.realpathSync.native(rootAbs); } catch (e) {}
  let current = rootAbs;
  for (const part of parts) {
    if (!part || /[. ]$|[:\x00-\x1f]|^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(part))
      throw new Error('非法文件名');
    current = guardPath.join(current, part);
    const st = guardFS.lstatSync(current, {throwIfNoEntry:false});
    if (st && st.isSymbolicLink()) {
      // 合法 Junction / 链接（真实目标仍在根目录内）放行；指向根外的拒绝（P1-7）。
      let real = '';
      try { real = guardFS.realpathSync.native(current); } catch (e) { throw new Error('链接路径无法解析'); }
      const rel = guardPath.relative(rootReal, real);
      if (rel === '' || (!rel.startsWith('..') && !guardPath.isAbsolute(rel))) continue;
      throw new Error('不允许链接路径（真实目标在根目录外）');
    }
  }
  return current;
}

function requestObject(raw) {
  const obj = JSON.parse(raw, (key,value) => {
    if (['__proto__','prototype','constructor'].includes(key)) throw new Error('非法字段');
    return value;
  });
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) throw new Error('需要 JSON 对象');
  return obj;
}

export {atomic,childPath,requestObject,nonce};
