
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
  let current = guardPath.resolve(root);
  for (const part of parts) {
    if (!part || /[. ]$|[:\x00-\x1f]|^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(part))
      throw new Error('非法文件名');
    current = guardPath.join(current, part);
    if (guardFS.lstatSync(current, {throwIfNoEntry:false})?.isSymbolicLink())
      throw new Error('不允许链接路径');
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
