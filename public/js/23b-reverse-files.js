// Only a handle from the foreground folder picker may be used for writes.
// File.name, webkitRelativePath and drag/drop entries are display/export names only.
const compare = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });
const folded = value => value.normalize('NFC').toLowerCase();
export const textName = name => name.replace(/\.[^./]+$/, '') + '.txt';
export const sortImages = rows => rows.sort((a, b) => compare.compare(a.path, b.path));

export async function directoryEntries(dir, prefix = '', out = []) {
  for await (const [name, handle] of dir.entries()) {
    if (handle.kind === 'directory') {
      await directoryEntries(handle, `${prefix}${name}/`, out);
    } else if (/\.(png|jpe?g|webp|gif|txt)$/i.test(name)) {
      out.push({ fullPath: prefix + name, handle, dir });
    }
  }
  return out;
}

async function readTxt(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const encoding = bytes[0] === 255 && bytes[1] === 254 ? 'utf-16le'
    : bytes[0] === 254 && bytes[1] === 255 ? 'utf-16be' : 'utf-8';
  const text = new TextDecoder(encoding, { fatal: true }).decode(bytes);
  if (text.includes('\0')) throw new Error('无法识别 TXT 编码');
  return { size: file.size, modified: file.lastModified, text };
}

export async function importImages(files, imageExts, { folder = false, writable = false } = {}) {
  const texts = new Map(), items = [], counts = new Map();
  for (const entry of files) {
    const path = String(entry.fullPath || entry.file?.name || '').replace(/\\/g, '/').replace(/^\/+/, '');
    const suffix = path.slice(path.lastIndexOf('.')).toLowerCase();
    if (folder && suffix === '.txt') {
      const key = folded(path);
      texts.set(key, texts.has(key) ? null : entry);
    } else if (imageExts.has(suffix)) {
      const key = folded(textName(path));
      counts.set(key, (counts.get(key) || 0) + 1);
      items.push({ entry, path, key });
    }
  }
  if (!items.length) throw new Error('没有找到支持的图片，请选择 PNG、JPG、WEBP 或 GIF。');
  const result = [];
  for (const { entry, path, key } of items) {
    const file = entry.file || await entry.handle.getFile();
    const match = texts.get(key);
    const row = { file, path, name: match?.file?.name || match?.handle?.name || textName(file.name),
      dir: writable ? entry.dir : null, imageHandle: entry.handle, base: null, text: '', dirty: false,
      revision: 0, blocked: '', error: '', failure: '', state: '待反推' };
    if (folder && (counts.get(key) > 1 || match === null)) row.blocked = '同名 TXT 冲突，不能自动写入';
    if (match) {
      try {
        row.base = await readTxt(match.file || await match.handle.getFile());
        row.text = row.base.text;
        row.state = row.text.trim() ? '已有正文' : '空 TXT';
      } catch { row.blocked = 'TXT 读取失败或编码未知，请先检查原文件'; }
    }
    result.push(row);
  }
  return sortImages(result);
}

export function operation(row, overwrite) {
  if (row.blocked || row.failure === 'uncertain') return 'blocked';
  if (row.dirty) {
    if (!row.text.trim()) return 'blocked';
    if (!row.dir) return 'keep';
    return row.base?.text.trim() && !overwrite ? 'blocked' : 'save';
  }
  if (row.base?.text.trim() && !(row.dir && overwrite)) return 'skip';
  return 'generate';
}

export async function checkDestination(row) {
  if (!row.dir || await row.dir.queryPermission({ mode: 'readwrite' }) !== 'granted') {
    throw new Error('文件夹写入权限已失效，请另存或重新打开文件夹');
  }
  const image = await row.imageHandle.getFile();
  if (image.size !== row.file.size || image.lastModified !== row.file.lastModified) {
    throw new Error('原图已变化，请重新打开文件夹');
  }
  let handle;
  try { handle = await row.dir.getFileHandle(row.name); }
  catch (e) { if (e.name !== 'NotFoundError') throw e; }
  if (!handle && !row.base) return null;
  if (handle && row.base) {
    const now = await readTxt(await handle.getFile());
    if (now.size === row.base.size && now.modified === row.base.modified && now.text === row.base.text) return handle;
  }
  throw new Error('同名 TXT 已被其他程序修改，请重新读取或另存');
}

export async function writeBeside(row, overwrite, { blank = false } = {}) {
  if (row.blocked) throw new Error(row.blocked);
  if (row.base && blank) return false;
  if (row.base?.text.trim() && !overwrite) throw new Error('已有正文，请确认覆盖或另存');
  const revision = row.revision;
  const text = blank ? '' : row.text;
  if (!blank && !text.trim()) throw new Error('不能用空白内容替换正文');
  const previous = await checkDestination(row);
  const file = previous || await row.dir.getFileHandle(row.name, { create: true });
  if (!previous) {
    const created = await file.getFile();
    if (created.size) throw new Error('刚刚出现了同名 TXT，未覆盖');
    row.base = { size: 0, modified: created.lastModified, text: '' };
  }
  if (!blank) {
    const stream = await file.createWritable({ mode: 'exclusive' });
    try {
      await stream.write(text);
      // Writes are staged until close; re-read the original after the model and before publication.
      await checkDestination(row);
      if (row.revision !== revision) throw new Error('写入期间正文已修改，请重新保存');
      await stream.close();
    } catch (error) {
      await stream.abort().catch(() => {});
      throw error;
    }
    const saved = await readTxt(await file.getFile());
    if (saved.text !== text) throw new Error('写入内容不一致，请检查 TXT');
    row.base = saved;
    if (row.revision === revision) {
      row.dirty = false;
      row.state = '已写入';
      row.failure = row.error = '';
    }
  } else if (!row.dirty) row.state = '空 TXT';
  return true;
}
