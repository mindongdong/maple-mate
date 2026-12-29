# ADR-0035 — 유저 단위 계정 모델: 키는 한 번 등록, 서버에는 참여 동의와 소식 설정만

- **상태:** 제안 (Proposed) — PR 머지로 채택. 구현은 이슈 #105
- **개정:** 2026-12-29 — 소유자 결정. 지금 참여 중인 사람의 강화·파괴 소식은 끈 채로 옮긴다(결정 2). 상위 10개 밖이어도 챌린저스 최고 레벨 1개는 더 저장한다(결정 4)
- **일자:** 2026-12-28
- **관련 문서:** 이슈 #103(이 결정)·#93(확정한 방향), [이관 계획](../account-model-migration-plan.md), [ADR-0001](0001-nexon-personal-key-model.md)(개인 키), [ADR-0006](0006-multi-character-data-model.md)(등록 모델), [ADR-0019](0019-user-install-dm-workspace.md)(DM 워크스페이스), [ADR-0024](0024-history-cache-account-key.md)(이력 캐시 이름표), [ADR-0025](0025-account-character-sync.md)(계정 동기화), [ADR-0031](0031-server-news.md)(소식 참여)
- **대체:** ADR-0006의 서버별 키, ADR-0019 결정 1·2(`guild_id=0` 별도 데이터), ADR-0025 결정 4·6(후보를 직접 고르기, 자동 동기화 없음)

## 맥락 (Context)

등록·캐릭터·구독의 키가 모두 `(guild_id, discord_user_id, …)`라서 서버나 DM을 옮길 때마다 키를 다시 넣어야 한다.
리뉴얼의 온보딩은 **키를 한 번 등록하면 끝**이고, 비교와 소식에는 **키가 있고 그 서버에서 참여에 동의한 사람만**
나온다. ADR-0001은 키 수명(무효·만료·갱신)을 미해결로 남겨 두었다.

## 결정 (Decision)

```mermaid
flowchart LR
  subgraph U["유저 단위 — 한 번"]
    P["user_profile<br/>키 · 키 상태 · 대표"]
    C["user_character<br/>캐릭터"]
    N["user_notification<br/>공지 · 썬데이 DM"]
    S["user_scheduler_subscription<br/>숙제 DM"]
    E["user_exp_snapshot<br/>일별 경험치"]
  end
  subgraph G["서버 단위"]
    M["news_member<br/>참여 동의 · 강화/파괴 소식"]
    W["guild_welcome<br/>환영한 기록"]
    CS["channel_settings<br/>소식 채널 · 공개 범위"]
    ST["news_state · news_pair_state<br/>소식 판정 기억"]
  end
  P --- C
  P --- N
  P --- S
  C --- E
  P -->|서버마다 동의| M
  M -->|처음 참여| W
  M --> ST
  CS --> ST
```

| 테이블 | PK | 열 |
| --- | --- | --- |
| `user_profile` | `discord_user_id` | `api_key_encrypted`, `key_registered_at`, `key_invalid_at`, `key_merge_notice`, `representative_ocid` |
| `user_character` | `discord_user_id, ocid` | `maple_nickname`, `level`, `world`, `pinned`, `excluded` |
| `user_notification` | `discord_user_id, kind` | `kind`는 `notice`, `sunday` |
| `user_scheduler_subscription` | `discord_user_id` | `hour`, `excluded_categories`, 켜짐 여부([ADR-0036](0036-dm-personal-scheduler.md): 알림을 꺼도 시각과 묶음을 남긴다) |
| `user_exp_snapshot` | `discord_user_id, ocid, snapshot_date` | 지금의 `exp_snapshot`에서 `guild_id`만 뺀다 |
| `news_member`(기존) | `guild_id, discord_user_id` | `enhance_news`, `destroy_news`를 더한다 |
| `guild_welcome` | `guild_id, discord_user_id` | `welcomed_at` |

1. **키·캐릭터·대표·개인 알림은 유저에 하나다.** DM도 같은 데이터를 쓰고 `guild_id=0`은 없앤다.
2. **서버에는 참여 동의와 소식 설정만 남는다.** 동의는 비교와 소식을 함께 허락한다. 테이블은 `news_member`를 이름
   그대로 쓴다. 뜻만 넓어지고, 이름을 바꾸면 이전 버전으로 되돌릴 때 깨진다.
   - **강화 소식과 파괴 소식은 서버마다 켜고 끈다.** 참여를 서버마다 정하므로 같은 행에 둔다. 새로 참여하면 둘 다 켜진 상태다.
     리뉴얼 전부터 참여 중인 사람은 둘 다 끈 채로 옮기고 본인이 내 설정에서 켠다.
     참여를 취소하면 이 설정도 지워진다.
   - **환영한 기록은 `guild_welcome`에 따로 둔다.** 참여를 취소해도 남아, 다시 참여할 때 환영을 또 올리지 않는다.
     `news_member`는 이전 버전이 행이 있으면 참여로 읽으므로, 취소한 사람의 행을 거기에 남기지 않는다.
3. **비교와 소식의 대상은 한 조건으로 정한다.** 지금 그 서버의 멤버이고, 그 서버의 참여 동의가 있고, 키가 있고,
   `key_invalid_at`이 비어 있다. 서버를 떠나도 동의 행은 남으므로 멤버인지 따로 확인한다.
4. **캐릭터는 계정의 레벨 상위 10개를 자동으로 저장한다.** 챌린저스에서 레벨이 가장 높은 캐릭터는 10위 밖이어도
   하나 더 저장한다. 갱신할 때 여기에 들지 않게 된 캐릭터는 뺀다. 단, 대표로 직접 지정한 캐릭터와 `pinned`(리뉴얼 전에
   직접 고른 캐릭터)는 순위나 계정과 상관없이 남긴다. 새로 `pinned`를 만드는 길은 없다. 본인이 내 설정에서 뺀 캐릭터는
   행을 지우지 않고 `excluded`로 표시한다. 목록·비교·수집에서 빠지고 자동 갱신이 되살리지 않으며, 상위 10개와 챌린저스
   1개는 뺀 캐릭터를 제외하고 고른다. 내 설정에서 다시 넣을 수 있다.
5. **키 수명은 네 상태다.**

```mermaid
stateDiagram-v2
  direction LR
  [*] --> 미등록
  미등록 --> 사용중: 등록
  사용중 --> 무효: OPENAPI00005
  무효 --> 사용중: 재등록
  사용중 --> 삭제: 본인이 삭제
  무효 --> 삭제: 본인이 삭제
  삭제 --> [*]
```

| 상태 | 저장 | 비교·소식 | 설정과 참여 동의 |
| --- | --- | --- | --- |
| 미등록 | 키 없음 | 제외 | 있으면 유지 |
| 사용중 | `key_registered_at` 기록. 다른 키로 교체하면 새 시각으로. 이관된 키는 비움 | 동의한 서버에서 포함 | 유지 |
| 무효 | `key_invalid_at` 기록, 그 키로 더 호출하지 않음 | 제외 | 유지. 재등록하면 그대로 복귀 |
| 삭제 | 유저 단위 행과 모든 서버의 참여 동의·환영 기록, 이력 캐시 삭제. 다시 등록하면 새 유저로 보고 환영한다 | 제외 | 함께 삭제 |

   키를 삭제하면 서버마다 `참여 취소`와 같은 처리를 한다. 비공개 스레드와 참여 현황판은 리뉴얼에서
   없어지지만([ADR-0034](0034-single-compare-command.md)), 남아 있는 동안에는 스레드에서 내보내고 현황판도 고친다. 행만
   지우면 스레드에 남아 다른 참여자의 소식을 계속 볼 수 있다.

   `OPENAPI00002`(권한 없음)도 지금은 `AUTH_INVALID`로 묶이지만 키가 죽었다는 뜻이 아니므로 무효로 바꾸지 않는다.
   만료는 넥슨이 따로 알려 주지 않으므로 무효와 같게 다룬다. 감지와 안내는 이슈 #109다.

## 검토한 대안 (Alternatives Considered)

- **유저마다 키 여러 개** — *기각.* 다른 계정의 이력까지 볼 수 있지만, 키를 고르고 지우는 화면이 생겨 "한 번 등록"이
  흐려진다.
- **서버별 등록을 두고 새 서버에 복사** — *기각.* 키 교체·삭제·무효를 모든 사본에 반영해야 하고, 같은 캐릭터를
  서버 수만큼 조회한다.
- **비교 동의와 소식 동의를 나눔** — *기각.* 서버마다 물을 것이 두 가지가 된다.
- **계정 캐릭터 전부 저장** — *기각.* 캐릭터가 96개인 계정이 있고, 저장한 캐릭터마다 매일 경험치를 조회한다.

## 결과 (Consequences)

- 새 서버에서는 참여 버튼만 누르면 된다. 여러 서버에 속해도 넥슨 조회는 유저당 한 번이다.
- 지금 `/스펙`에 나오는 유저라도 소식에 참여하지 않았거나 키가 없으면 전환 뒤 비교에서 빠진다. 버튼 한 번 또는
  키 등록으로 돌아온다.
- 키가 유저에 하나라 다른 넥슨 계정의 강화 이력과 숙제는 볼 수 없고, 그 계정 캐릭터의 숙제 알림도 끊긴다.
  그 계정의 캐릭터는 `pinned`로 남아 스펙과 경험치는 계속 조회된다.
- 기존 유저는 캐릭터가 10개를 넘을 수 있어 매일 조회가 그만큼 는다.
- 레벨 상위 10개는 월드를 가리지 않는다. 본서버 고레벨이 많은 계정도 챌린저스 1개를 따로 저장하므로 챌린저스 비교에
  나온다. 계정마다 매일 조회할 캐릭터가 하나까지 는다. 구현은 이슈 #108이다.
