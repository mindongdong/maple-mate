/** 공유 링크의 저장소를 읽는다 (#368, ADR-0038). 올리고 지우는 쪽은 봇의 maple_mate/share/storage.py.
 *  저장소의 주소와 키, 링크의 코드는 오류의 글에 넣지 않는다. */
import { createHash, createHmac } from 'node:crypto'

const TIMEOUT = 5000 // 한 요청을 기다리는 시간(ms)
const INFO_VERSION = 1 // 봇의 share/service.py 와 같다
const EMPTY = createHash('sha256').digest('hex') // 읽을 때는 본문이 없다

/** 저장소가 답하지 않았거나 읽을 수 없는 답을 했다. */
export class StoreError extends Error {}

/** AWS Signature Version 4 의 Authorization 머리글. headers 는 소문자 이름이고 모두 서명한다. */
export function sign({ region, keyId, secret }, path, headers) {
  const hmac = (key, text) => createHmac('sha256', key).update(text).digest()
  const sorted = Object.keys(headers).sort()
  const names = sorted.join(';')
  const lines = sorted.map((name) => `${name}:${headers[name]}`)
  const request = ['GET', path, '', ...lines, '', names, headers['x-amz-content-sha256']]
  const hashed = createHash('sha256').update(request.join('\n')).digest('hex')
  const at = headers['x-amz-date']
  const scope = `${at.slice(0, 8)}/${region}/s3/aws4_request`
  const parts = [...scope.split('/'), `AWS4-HMAC-SHA256\n${at}\n${scope}\n${hashed}`]
  const signature = parts.reduce(hmac, `AWS4${secret}`).toString('hex')
  return `AWS4-HMAC-SHA256 Credential=${keyId}/${scope},SignedHeaders=${names},Signature=${signature}`
}

/** 요청할 때 읽는다. 없어도 사이트의 다른 쪽은 빌드되고 열린다. */
function bucket() {
  const [endpoint, name, region, keyId, secret] = [
    'SHARE_BUCKET_ENDPOINT',
    'SHARE_BUCKET_NAME',
    'SHARE_BUCKET_REGION',
    'SHARE_BUCKET_READ_ACCESS_KEY_ID',
    'SHARE_BUCKET_READ_SECRET_ACCESS_KEY',
  ].map((key) => process.env[key]?.trim())
  if (!(endpoint && name && region && keyId && secret)) throw new StoreError('변수가 없음')
  const host = `${name}.${endpoint.replace(/^https:\/\//, '').replace(/\/$/, '')}`
  return { host, region, keyId, secret }
}

/** 파일의 내용. 없으면 null. */
async function read(code, file) {
  const { host, ...keys } = bucket()
  const path = `/s/${code}/${file}`
  const headers = {
    'x-amz-content-sha256': EMPTY,
    'x-amz-date': new Date().toISOString().replace(/[-:]|\.\d+/g, ''),
  }
  const authorization = sign(keys, path, { ...headers, host })
  const response = await fetch(`https://${host}${path}`, {
    headers: { ...headers, authorization },
    cache: 'no-store',
    redirect: 'manual',
    signal: AbortSignal.timeout(TIMEOUT),
  })
  const body = Buffer.from(await response.arrayBuffer())
  if (response.status === 200) return body
  // 저장소의 이름이 틀려도 404 다. 끝난 링크로 보이면 아무도 모른다
  if (response.status === 404 && !body.includes('NoSuchBucket')) return null
  throw new StoreError(response.status)
}

/** 열린 링크의 글. 끝났으면 null. 만료된 파일은 저장소에 하루까지 남을 수 있어 시각을 본다. */
export async function readInfo(code) {
  const body = await read(code, 'info.json')
  if (!body) return null
  const info = JSON.parse(body)
  if (info?.version !== INFO_VERSION) throw new StoreError('모르는 info.json')
  if (!(Date.parse(info.expires_at) > Date.now())) return null
  if (Number.isNaN(Date.parse(info.as_of))) throw new StoreError('값의 시각이 틀린 info.json')
  return info
}

/** 열린 링크의 그림. 끝났으면 null. */
export async function readPicture(code, file) {
  return (await readInfo(code)) && read(code, file)
}
