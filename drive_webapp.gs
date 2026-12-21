/**
 * 적합 공고 엑셀·첨부를 구글 드라이브 폴더에 올리는 웹앱 (sheet_export.py가 호출).
 * 설치 방법은 README.md "구글 드라이브 연결" 참고. 이 웹앱은 아래 폴더 안에서만 파일을 만들고 고친다.
 */
const FOLDER = '여기에 드라이브 폴더 링크를 붙여 넣으세요';   // 예: https://drive.google.com/drive/folders/1AbC...

// 회사 정보 최신화(company_sync.py)와 제안서 초안이 읽는 회사 자료 폴더 — 사업자등록증·직접생산확인증명서·인증서·회사소개서·
// 예전 제안서·사업계획서·제안서공통자료 등. 기본은 위 FOLDER 아래 '회사자료' 폴더(하위 폴더 포함)를 자동으로 쓴다.
// 다른 곳의 폴더를 쓰려면 아래에 링크를 넣는다(여러 개 가능 — 넣으면 '회사자료' 자동 인식 대신 이것만 쓴다).
// 웹앱은 이 폴더들 밖의 파일 내용은 내주지 않는다.
const COMPANY_SUB = '회사자료';
const COMPANY_FOLDERS = [
  // 'https://drive.google.com/drive/folders/...',
];

const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const ATTACH = '첨부파일';   // 공고별 첨부 폴더를 모아 두는 폴더 — 위 폴더에는 엑셀과 이 폴더만 남는다

function root_() {
  return DriveApp.getFolderById(FOLDER.match(/[-\w]{25,}/)[0]);
}

/** 공고별 첨부 폴더: 첨부파일 폴더 안에서 찾고, 예전에 바깥에 만들어진 것은 안으로 옮기고, 없으면 만든다. */
function noticeFolder_(root, name) {
  let it = root.getFoldersByName(ATTACH);
  const base = it.hasNext() ? it.next() : root.createFolder(ATTACH);
  it = base.getFoldersByName(name);
  if (it.hasNext()) return it.next();
  it = root.getFoldersByName(name);
  if (it.hasNext() && name !== ATTACH) return it.next().moveTo(base);
  return base.createFolder(name);
}

/** 처음 한 번 실행해 권한을 승인한다. 실행 로그에 폴더 이름이 나오면 연결된 것. */
function setup() {
  Logger.log('연결된 폴더: ' + root_().getName());
  const roots = companyRoots_();
  roots.forEach(f => Logger.log('회사 자료 폴더: ' + f.getName()));
  if (!roots.length) Logger.log('회사 자료 폴더 없음 — 위 폴더 안에 \'' + COMPANY_SUB + '\' 폴더를 만들면 자동으로 읽는다');
  UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/about?fields=user', {headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken()}});   // 구글 문서 내보내기 권한 승인용
}

function folderId_(link) {
  return String(link).match(/[-\w]{25,}/)[0];
}

function companyRoots_() {
  const set = COMPANY_FOLDERS.filter(String);
  if (set.length) return set.map(u => DriveApp.getFolderById(folderId_(u)));
  const it = root_().getFoldersByName(COMPANY_SUB);
  return it.hasNext() ? [it.next()] : [];
}

/** 회사 자료 폴더 아래 파일 전부 (경로 포함) */
function walk_(folder, path, out, depth) {
  const files = folder.getFiles();
  while (files.hasNext() && out.length < 3000) {
    const f = files.next();
    out.push({id: f.getId(), name: f.getName(), path: path, mime: f.getMimeType(),
              modified: f.getLastUpdated().toISOString(), size: f.getSize(), url: f.getUrl()});
  }
  if (depth >= 8) return;
  const subs = folder.getFolders();
  while (subs.hasNext()) {
    const s = subs.next();
    walk_(s, path + '/' + s.getName(), out, depth + 1);
  }
}

/** 파일이 회사 자료 폴더(하위 포함) 안에 있는지 — 웹앱 주소만 알면 누구나 부를 수 있어 다른 파일은 내주지 않는다 */
function inCompany_(file) {
  const roots = companyRoots_().map(f => f.getId());
  const stack = [];
  let it = file.getParents();
  while (it.hasNext()) stack.push(it.next());
  for (let guard = 0; stack.length && guard < 300; guard++) {
    const f = stack.pop();
    if (roots.indexOf(f.getId()) >= 0) return true;
    it = f.getParents();
    while (it.hasNext()) stack.push(it.next());
  }
  return false;
}

// 구글 문서·시트·슬라이드는 파이썬이 읽을 수 있는 형식으로 내보낸다
const EXPORT = {
  'application/vnd.google-apps.document': ['application/vnd.openxmlformats-officedocument.wordprocessingml.document', '.docx'],
  'application/vnd.google-apps.spreadsheet': [XLSX, '.xlsx'],
  'application/vnd.google-apps.presentation': ['application/pdf', '.pdf'],
};

function doPost(e) {
  let out;
  try {
    out = handle_(JSON.parse(e.postData.contents));
  } catch (err) {
    out = {error: String(err)};
  }
  return ContentService.createTextOutput(JSON.stringify(out)).setMimeType(ContentService.MimeType.JSON);
}

function handle_(q) {
  const root = root_();
  if (q.action === 'get') {            // 엑셀 내려받기
    const it = root.getFilesByName(q.name);
    if (!it.hasNext()) return {exists: false};
    return {exists: true, b64: Utilities.base64Encode(it.next().getBlob().getBytes())};
  }
  if (q.action === 'put') {            // 엑셀 올리기 — 이미 있으면 같은 파일의 내용만 바꿔 링크를 유지
    const blob = Utilities.newBlob(Utilities.base64Decode(q.b64), XLSX, q.name);
    const it = root.getFilesByName(q.name);
    if (!it.hasNext()) return {url: root.createFile(blob).getUrl()};
    const f = it.next();
    try {
      Drive.Files.update({}, f.getId(), blob, {supportsAllDrives: true});   // 편집기 왼쪽 "서비스"에 Drive API를 추가해야 동작 (공유 드라이브 안의 파일은 supportsAllDrives 필요)
      return {url: f.getUrl()};
    } catch (err) {                    // Drive 서비스가 없으면 새 파일로 교체 (파일 링크가 바뀜)
      const url = root.createFile(blob).getUrl();
      f.setTrashed(true);
      return {url: url, recreated: String(err)};
    }
  }
  if (q.action === 'folder') {         // 공고별 첨부 폴더 (첨부파일 폴더 안에 만든다)
    return {url: noticeFolder_(root, q.name).getUrl(), parent: ATTACH};
  }
  if (q.action === 'upload') {         // 첨부 올리기 — 같은 이름이 이미 있으면 그대로 둔다 (replace면 내용 교체)
    const folder = noticeFolder_(root, q.folder);
    const blob = Utilities.newBlob(Utilities.base64Decode(q.b64), q.mime || 'application/octet-stream', q.name);
    const it = folder.getFilesByName(q.name);
    if (!it.hasNext()) return {url: folder.createFile(blob).getUrl()};
    const f = it.next();
    if (!q.replace) return {url: f.getUrl(), existed: true};
    try {                                // replace: 같은 파일의 내용만 바꿔 링크를 유지 (공고내용.txt)
      Drive.Files.update({}, f.getId(), blob, {supportsAllDrives: true});
      return {url: f.getUrl(), replaced: true};
    } catch (err) {
      const url = folder.createFile(blob).getUrl();
      f.setTrashed(true);
      return {url: url, recreated: String(err)};
    }
  }
  if (q.action === 'company_list') {   // 회사 자료 폴더의 파일 목록 (company_sync.py가 바뀐 파일만 골라 받는다)
    const roots = companyRoots_();
    if (!roots.length) return {unset: true, files: []};
    const out = [];
    roots.forEach(f => walk_(f, f.getName(), out, 0));
    return {files: out};
  }
  if (q.action === 'company_get') {    // 회사 자료 한 개 내려받기
    const f = DriveApp.getFileById(q.id);
    if (!inCompany_(f)) throw new Error('회사 자료 폴더 밖의 파일');
    const ex = EXPORT[f.getMimeType()];
    if (ex) {
      const r = UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/' + f.getId() + '/export?mimeType=' + encodeURIComponent(ex[0]),
                                  {headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken()}, muteHttpExceptions: true});
      if (r.getResponseCode() !== 200) return {skipped: '내보내기 실패 HTTP ' + r.getResponseCode()};
      return {name: f.getName() + ex[1], b64: Utilities.base64Encode(r.getBlob().getBytes())};
    }
    if (f.getSize() > 20 * 1024 * 1024) return {skipped: '20MB 초과'};
    return {name: f.getName(), b64: Utilities.base64Encode(f.getBlob().getBytes())};
  }
  if (q.action === 'company_put') {    // 회사 자료 폴더 맨 위에 파일 올리기(같은 이름은 새것으로 교체) — 제안서공통자료 등
    const roots = companyRoots_();
    if (!roots.length) throw new Error('회사 자료 폴더 없음');
    const name = String(q.name || '').replace(/[\\/]/g, '_');
    if (!name) throw new Error('파일 이름 없음');
    const old = roots[0].getFilesByName(name);
    while (old.hasNext()) old.next().setTrashed(true);
    const blob = Utilities.newBlob(Utilities.base64Decode(q.b64), q.mime || 'text/markdown', name);
    return {url: roots[0].createFile(blob).getUrl()};
  }
  throw new Error('알 수 없는 요청: ' + q.action);
}
