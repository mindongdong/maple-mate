"""경험치 그래프가 올라간 디스코드 메시지 시안. PC(첨부 550px)와 휴대폰(폭 390) 모습이다.

레포 폴더에서: PYTHONPATH=. uv run python docs/mockups/exp-graph/messages.py
"""

import importlib.util
from pathlib import Path

from PIL import Image

from maple_mate.bot.canvas import NEUTRAL

HERE = Path(__file__).resolve().parent


def discord():
    """메시지를 그리는 함수는 카드 변형 시안의 것을 쓴다."""
    path = HERE.parent / "card-variants" / "draw.py"
    spec = importlib.util.spec_from_file_location("card_variants_draw", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.message


def side(name, *images, gap=40):
    size = (
        sum(i.width for i in images) + gap * (len(images) + 1),
        max(i.height for i in images) + gap * 2,
    )
    sheet, x = Image.new("RGB", size, (30, 31, 34)), gap
    for image in images:
        sheet.paste(image, (x, gap))
        x += image.width + gap
    sheet.save(HERE / name, optimize=True)


if __name__ == "__main__":
    message = discord()
    weekly = Image.open(HERE / "weekly-7.png").convert("RGB")
    text = (
        "지난 7일 동안 친구들이 오른 모습이에요\n1월 11일 10:00 기준 · NEXON Open API"
    )
    for name, row in (
        ("message-weekly.png", ["*비교하기", "내 설정"]),
        ("message-weekly-30.png", ["*비교하기", "30일 보기", "내 설정"]),
    ):
        side(
            name,
            *(
                message(w, card=weekly, embed=(NEUTRAL, text, None), buttons=[row])
                for w in (640, 390)
            ),
        )
    level = Image.open("tests/cards/레벨, 1위 있음.png").convert("RGB")
    ten = Image.open(HERE / "close10-30.png").convert("RGB")
    text = "12월 29일 21:04 기준 · NEXON Open API"
    side(
        "message-compare.png",
        message(
            640,
            card=level,
            embed=(NEUTRAL, text, None),
            buttons=[
                ["전투력", "*레벨", "강화 운", "아이템"],
                ["경험치 그래프", "전체 순위"],
            ],
        ),
        message(
            640,
            card=ten,
            embed=(NEUTRAL, text, None),
            buttons=[["7일", "*30일", "돌아가기"]],
        ),
    )
