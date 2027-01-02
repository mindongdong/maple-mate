# 메이트 웹사이트 배포 런북 (`site/` · Nextra v4 → Vercel)

> 코드: `site/` (Next.js 15 + Nextra 4 App Router). 디자인 결정: [website-design-decisions.md](./website-design-decisions.md).
> **공개 시점**: 사이트는 봇과 함께 내보낸다. 사이트만 먼저 나가면 아직 없는 화면을 안내하게 된다.

## 로컬 개발

```bash
cd site
npm install          # zod 4.1.12 로 고정됨(아래 "알려진 함정" 참조)
npm run dev          # http://localhost:3000
npm run build        # 프로덕션 빌드 검증 (배포 전 필수)
```

## Vercel 설정 (운영자 1회)

Vercel 은 이 저장소의 **하위 디렉터리** `site/` 를 루트로 배포한다.

1. Vercel 대시보드 → **Add New… → Project** → `mindongdong/maple-mate` import.
2. **Root Directory** = `site` 로 지정 (Edit → `site` 선택). ← **핵심**. 이걸 안 하면 저장소 루트(파이썬 봇)를 빌드하려다 실패.
3. **Framework Preset** = Next.js (자동 감지). Build Command / Output 은 기본값 그대로.
4. **Environment Variables** 등록:
   | 키 | 값(예) | 용도 |
   |---|---|---|
   | `NEXT_PUBLIC_SITE_URL` | `https://<확정도메인>` | OG·canonical URL 절대경로 |
   | `NEXT_PUBLIC_INVITE_URL` | `https://discord.com/oauth2/authorize?client_id=<봇ID>&scope=bot%20applications.commands&permissions=52224` | `서버에 초대하기`. `내 계정에 추가` 링크도 이 값의 `client_id`로 만든다 |
   두 값은 `site/lib/site.ts` 가 읽는다. 미설정 시 플레이스홀더로 폴백(빌드는 통과하나 초대 링크가 동작 안 함).
5. Deploy.

## 공유 링크의 저장소

`/s/<코드>`는 공유용 저장소를 읽는다([ADR-0038](adr/0038-share-links.md)). 아래 다섯 변수가 없어도 사이트의 다른 쪽은 빌드되고 열린다. `/s/<코드>`만 `지금은 열 수 없어요`(503)다.

Railway 화면의 이름은 조금 다를 수 있다([문서](https://docs.railway.com/storage-buckets)). `Deploy`를 누르기 전마다 대기 중인 변경에 적은 것만 있는지 본다.

### 저장소와 봇의 변수

1. **저장소:** Railway의 프로젝트 화면 → `Create` → `Bucket`. 이름은 `share-bucket`, 지역은 DB와 같은 싱가포르. 지역은 나중에 바꿀 수 없고 처리방침에 적는다. `backup-bucket`은 쓰지 않는다. `Deploy`. 배포해야 다음의 규칙을 넣을 수 있다.
2. **31일 삭제 규칙:** `share-bucket` → `Settings` → `Delete old files (lifecycle rules)` → 모든 파일, `31`일 → `Deploy`. 봇이 30일에 지우고, 이 규칙은 봇이 지우지 못한 파일을 지운다. 30일보다 짧으면 열려 있는 링크가 깨진다. `backup-bucket`에 넣지 않는다.
3. **주소 방식:** `share-bucket` → `Credentials`의 주소 방식이 virtual-hosted인지 본다. 아니면 봇과 사이트가 저장소를 찾지 못한다. 그때는 여기서 멈춘다. 4번의 변수를 넣지 않고 `SHARE_LINKS`도 켜지 않은 채, 화면에 나온 주소 방식의 이름만 총괄에게 알린다. 코드를 먼저 고쳐야 한다.
4. **봇의 변수:** 봇 서비스 → `Variables`에 아래 다섯 줄을 **한꺼번에** 넣고 `Deploy`를 한 번만 누른다. 일부만 넣으면 새로 켜지는 봇이 뜨지 않는다. 지울 때도 다섯 개를 한꺼번에 지운다. **이 `Deploy`는 운영 봇을 한 번 다시 켠다.** 정시와 15분의 배수는 피하고, 누른 뒤 봇이 온라인인지 본다. 값이 아니라 참조라 키를 옮겨 적지 않는다. `SHARE_LINKS`는 아직 넣지 않는다.

   ```
   SHARE_BUCKET_ENDPOINT=${{share-bucket.ENDPOINT}}
   SHARE_BUCKET_NAME=${{share-bucket.BUCKET}}
   SHARE_BUCKET_REGION=${{share-bucket.REGION}}
   SHARE_BUCKET_ACCESS_KEY_ID=${{share-bucket.ACCESS_KEY_ID}}
   SHARE_BUCKET_SECRET_ACCESS_KEY=${{share-bucket.SECRET_ACCESS_KEY}}
   ```

### 사이트의 변수

1. Railway → `share-bucket` → **Credentials** → **Add read-only credentials**.
2. Vercel → 프로젝트 → **Settings → Environment Variables**. 환경은 **Production**만 고른다. 값은 Railway의 같은 탭에서 바로 옮기고 다른 곳에 적지 않는다. 키 두 개는 **Sensitive**로 둔다.

   | 키 | Railway의 값 | 봇의 변수 |
   |---|---|---|
   | `SHARE_BUCKET_ENDPOINT` | `ENDPOINT`(`https://...`) | 같은 값 |
   | `SHARE_BUCKET_NAME` | `BUCKET`. 화면에 보이는 이름이 아니다 | 같은 값 |
   | `SHARE_BUCKET_REGION` | `REGION` | 같은 값 |
   | `SHARE_BUCKET_READ_ACCESS_KEY_ID` | `READ_ONLY_ACCESS_KEY_ID` | **다르다.** 봇의 키는 쓸 수도 있어 넣지 않는다 |
   | `SHARE_BUCKET_READ_SECRET_ACCESS_KEY` | `READ_ONLY_SECRET_ACCESS_KEY` | **다르다** |

   이름을 `NEXT_PUBLIC_`으로 시작하지 않는다. 그러면 브라우저로 나간다.
3. **Deployments** → 지금 배포의 메뉴 → **Redeploy**. 변수는 새 배포부터 읽힌다. `/s/<코드>`가 든 0.3.0이 아직 나가지 않았으면 누르지 않는다. 0.3.0의 배포가 읽는다.
4. 0.3.0의 사이트가 나간 뒤 `https://maplemate.site/s/aaaaaaaaaaaaaaaaaaaaaa`(a 22개)를 연다. 글자 수가 다르면 저장소를 읽지 않아 변수가 틀려도 끝난 링크로 보인다.

   | 보이는 것 | 뜻 |
   |---|---|
   | `이 링크는 끝났어요` | 맞다. 저장소가 그런 파일이 없다고 답했다 |
   | `지금은 열 수 없어요` | 값이 없거나 틀렸다. Vercel의 **Logs**에 `공유 링크를 읽지 못함:`과 까닭이 있다. `변수가 없음`, `403`(키나 지역), `404`(저장소의 이름), `TypeError`(주소) |

5. 봇에서 링크를 만든 뒤 휴대폰의 카카오톡과 디스코드에서 미리보기, `메이트 알아보기`, `우리 서버에 초대하기`, 보내는 화면을 본다.

`NEXT_PUBLIC_SITE_URL`이 봇이 보내는 주소와 같아야 한다. 다르면 카카오톡이 미리보기를 그리지 않는다.

## 커스텀 도메인 (D11·website-docs-plan 결정 8)

1. Vercel 프로젝트 → **Settings → Domains → Add** → 도메인 입력.
2. 도메인 등록기관(가비아/Cloudflare 등)에서 안내되는 **A / CNAME** 레코드 추가.
3. 전파 후 HTTPS 자동 발급 확인.
4. 도메인 확정 즉시 `NEXT_PUBLIC_SITE_URL` 를 그 값으로 갱신 → 재배포(OG 절대경로 정합).
5. 확정 도메인을 [service-launch-copy] 의 넥슨 OpenAPI 서비스 URL 로도 반영.

## 알려진 함정

- **zod 핀**: `nextra@4.6.1` 은 `zod ^4.1.12` 를 선언하지만, 최신 `zod@4.4.x` 에서 `z.custom()` 의
  `undefined` 처리가 바뀌어 Nextra `Layout` 의 `children` 스키마가 `"expected nonoptional, received undefined"`
  로 깨진다. → `site/package.json` 의 `overrides.zod = "4.1.12"` 로 고정. Nextra 상향 시 재검토.
- **postcss 덮어쓰기**: Next 15가 취약한 `postcss@8.4.31`에 묶여 있어 `overrides.postcss = "^8.5.23"`으로 올린다.
  Next가 스스로 올리면 지운다.
- **검색 비활성**: MVP 는 `next.config.mjs` 에서 `search: false`(Pagefind 미도입). 후속 활성 시
  `-D pagefind` 추가 + postbuild 인덱싱.
- **카드 그림**: `site/public/shots/`의 카드는 `uv run python site/scripts/render_demo_shots.py`로 뽑는다. 카드가 바뀌면
  `tests/test_site.py`가 실패하므로 다시 뽑아 함께 커밋한다.
- **옛 주소**: `/tutorial`은 옛 봇 메시지의 버튼이 연다. `next.config.mjs`가 `/getting-started`로 넘기며, 지우지 않는다.
  시작하기의 절 id(`#api-key` 등)도 봇이 가리키므로 바꾸지 않는다.

## 유입 (website-docs-plan 미니결정)

배포 후: 초대 링크 상단 노출 · koreanbots 등록 · 인벤 홍보 · Vercel Analytics(선택).
