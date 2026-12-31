"""봇 가동 중인 서버의 수동 썬데이 HTTP 엔드포인트를 호출 (라이브 검증, 작업지시서 #5).

POST http://localhost:8080/sunday/broadcast 에 Bearer 토큰 + JSON 바디(제목·링크·기간)를
보내고 응답 {sent,total,dm_sent}(보낸 채널, 전체 채널, DM 을 받은 사람)을 출력한다. 봇 + uvicorn 이
떠 있어야 하고, 썬데이 알림을 켠 채널과 DM 모두에 실제로 나간다. 잘못된 토큰/빈 제목으로 401·422 도
이 도구로 확인할 수 있다.

휴일 주간에는 쓰지 않는다. 봇이 매일 10:10~21:10 매시에 보고 올라온 날에 보낸다(#380). 제목이 바뀌었거나
넥슨 API 가 하루 종일 안 될 때만 쓴다. 보낸 주에는 자동 발송이 다시 나가지 않는다.
봇은 모두에게 보낸 뒤에 답한다. 시간이 넘으면 다시 실행하지 말고 썬데이 채널을 먼저 본다.
제목과 기간은 100자까지다. 꾸밈과 링크는 풀리지 않고 글자로 보인다.

실행:
    uv run python -m scripts.trigger_sunday "<제목>" ["<링크>"] ["<기간>"] ["<이미지URL>"]
    예) uv run python -m scripts.trigger_sunday "썬데이 메이플 (테스트)" \\
            "https://maplestory.nexon.com/News/Event" "6/9 ~ 6/15" \\
            "https://ssl.nexon.com/.../banner.jpg"
"""

from __future__ import annotations

import sys

import httpx

from maple_mate.config import load_config

URL = "http://localhost:8080/sunday/broadcast"
# DM 은 한 사람씩 보낸다. 한 사람에 1초로 잡아 600명까지 기다린다
WAIT_S = 600
TIMED_OUT = (
    "답을 기다리다 시간이 넘었어요. 봇은 아직 보내고 있을 수 있어요.\n"
    "다시 실행하지 말고 먼저 썬데이 채널을 보세요. 이미 올라왔으면 다시 보내지 않아도 돼요."
)


def main(title: str, link: str | None, period: str | None, image: str | None) -> None:
    config = load_config()
    body: dict[str, str] = {"title": title}
    if link:
        body["link"] = link
    if period:
        body["period"] = period
    if image:
        body["image"] = image
    headers = {"Authorization": f"Bearer {config.operator_token}"}
    try:
        resp = httpx.post(URL, json=body, headers=headers, timeout=WAIT_S)
    except httpx.TimeoutException:
        print(TIMED_OUT, file=sys.stderr)
        raise SystemExit(1) from None
    print(f"HTTP {resp.status_code}: {resp.text}")


if __name__ == "__main__":
    if not 2 <= len(sys.argv) <= 5:
        print(
            'usage: uv run python -m scripts.trigger_sunday "<제목>" ["<링크>"] ["<기간>"] ["<이미지URL>"]',
            file=sys.stderr,
        )
        raise SystemExit(2)
    arg_title = sys.argv[1]
    arg_link = sys.argv[2] if len(sys.argv) >= 3 else None
    arg_period = sys.argv[3] if len(sys.argv) >= 4 else None
    arg_image = sys.argv[4] if len(sys.argv) == 5 else None
    main(arg_title, arg_link, arg_period, arg_image)
