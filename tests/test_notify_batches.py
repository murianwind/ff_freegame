"""BDD 스타일 검증: 알림은 10개씩 끊어 전부 보내고, Discord는 게임별 임베드로 보낸다."""
import types
import unittest
from datetime import datetime
from unittest import mock

import test_notify_retry as base

logic = base.logic


def games(count, **kwargs):
    return [base.game(f"g{i}", title=f"Game {i}", **kwargs) for i in range(count)]


def embeds_of(poster):
    return [body["embeds"] for channel, body in poster.posts if channel == "discord"]


class 열_개씩_끊어_전부_보낸다(base.알림_환경):
    def test_25개면_10개_10개_5개로_세_번에_걸쳐_모두_보내고_알림_처리한다(self):
        # When: 신규 게임 25개를 알린다
        self.notify(games(25))
        # Then: Discord는 임베드 10, 10, 5개, Telegram도 세 번에 나눠 보낸다
        self.assertEqual([len(e) for e in embeds_of(self.poster)], [10, 10, 5])
        self.assertEqual(len(self.poster.texts("telegram")), 3)
        # And: 25개 모두 알림 처리된다(다음 수집으로 미루지 않는다)
        self.assertEqual(self.store.notified, {f"g{i}" for i in range(25)})

    def test_정확히_10개면_한_번에_보내고_쪽수_표시는_없다(self):
        self.notify(games(10))
        self.assertEqual([len(e) for e in embeds_of(self.poster)], [10])
        self.assertEqual(self.poster.posts[0][1]["content"], "**무료 게임 알림**")

    def test_여러_번에_나눠_보내면_머리말에_몇_번째인지_표시한다(self):
        self.notify(games(11))
        contents = [body["content"] for channel, body in self.poster.posts if channel == "discord"]
        self.assertEqual(contents, ["**무료 게임 알림** (1/2)", "**무료 게임 알림** (2/2)"])
        self.assertEqual(self.poster.texts("telegram")[0].split("\n")[0], "무료 게임 알림 (1/2)")

    def test_10개씩_상한용_상수는_남아_있지_않다(self):
        self.assertFalse(hasattr(logic, "MAX_GAMES_PER_ROUND"))

    def test_한_묶음이_실패하면_그_묶음의_게임만_재시도_대기로_넘기고_나머지는_보낸다(self):
        # Given: Discord 두 번째 요청부터 실패한다(Telegram은 정상)
        calls = {"n": 0}

        def post(url, json=None, **kwargs):
            if url != base.TELEGRAM_URL:
                calls["n"] += 1
                if calls["n"] == 2:
                    raise ConnectionError("rate limited")
            return types.SimpleNamespace(raise_for_status=lambda: None)

        # When
        with mock.patch.object(logic.requests, "post", post, create=True):
            self.notify(games(25))
        # Then: 첫 묶음과 셋째 묶음 15개는 보냈고, 둘째 묶음 10개만 5분 뒤 다시 보낸다
        sent = {key[1] for key, channels in self.store.sent.items() if "discord" in channels}
        self.assertEqual(sent, {f"g{i}" for i in list(range(10)) + list(range(20, 25))})
        self.assertEqual([call[0] for call in self.timers.calls], [300])


class Discord_게임별_임베드(base.알림_환경):
    def setUp(self):
        super().setUp()
        self.settings.values["notify_telegram_bot_token"] = ""

    def first_embed(self, **fields):
        # 한 테스트에서 여러 번 불러도 서로 영향이 없도록 매번 새 게임으로 보낸다.
        self.poster.posts.clear()
        self.calls = getattr(self, "calls", 0) + 1
        item = base.game("a" if self.calls == 1 else f"a{self.calls}", title="Free Game", platform="epic")
        item.update(fields)
        self.notify([item])
        return self.poster.posts[0][1]["embeds"][0]

    def test_제목은_스토어_링크이고_설명에_플랫폼과_메타크리틱을_담는다(self):
        embed = self.first_embed(metacritic_score=88)
        self.assertEqual(embed["title"], "🆕 Free Game")
        self.assertEqual(embed["url"], "https://store.example/app/a")
        self.assertEqual(embed["description"], "Epic · MC 88")

    def test_이미_알린_게임이거나_점수가_없으면_해당_표시를_넣지_않는다(self):
        embed = logic._discord_embed({"title": "Free Game", "platform": "epic", "is_new": False}, set())
        self.assertEqual((embed["title"], embed["description"]), ("Free Game", "Epic"))

    def test_무료_종료_시각은_보는_사람의_시간대로_보이도록_디스코드_타임스탬프로_쓴다(self):
        # Given: UTC 2026-12-31 16:00(한국 시간 2027-01-01 01:00)에 끝나는 게임
        embed = self.first_embed(free_end="2026-12-31T16:00:00Z")
        # Then: 같은 순간의 유닉스 시각을 쓴다(UTC 시각을 그대로 보여 주지 않는다)
        self.assertEqual(embed["description"], "Epic · <t:1798732800:f>까지")

    def test_시간대가_없는_종료_시각은_UTC로_본다(self):
        embed = self.first_embed(free_end=datetime(2026, 12, 31, 16, 0, 0))
        self.assertIn("<t:1798732800:f>", embed["description"])

    def test_이미지가_있으면_큰_이미지로_붙인다(self):
        embed = self.first_embed(image_url="https://img.example/a.png")
        self.assertEqual(embed["image"], {"url": "https://img.example/a.png"})
        self.assertNotIn("thumbnail", embed)

    def test_CheapShark_작은_캡슐_이미지는_큰_이미지로_늘리지_않고_썸네일로_붙인다(self):
        for url in ("https://img.example/a.png",
                    "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/897450/capsule_231x87.jpg"):
            embed = self.first_embed(platform="cheapshark", image_url=url)
            self.assertEqual(embed["thumbnail"], {"url": url})
            self.assertNotIn("image", embed)

    def test_CheapShark_항목도_Steam_헤더나_Epic_이미지처럼_큰_이미지면_큰_이미지로_붙인다(self):
        for url in ("https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/897450/header.jpg",
                    "https://cdn1.epicgames.com/spt-assets/4a45/two-skateboards.jpg"):
            embed = self.first_embed(platform="cheapshark", image_url=url)
            self.assertEqual(embed["image"], {"url": url})
            self.assertNotIn("thumbnail", embed)

    def test_http가_아닌_이미지_주소는_붙이지_않는다(self):
        embed = self.first_embed(image_url="javascript:alert(1)")
        self.assertNotIn("thumbnail", embed)
        self.assertNotIn("image", embed)

    def test_게임_소개가_있으면_정보_줄_아래에_짧게_붙인다(self):
        embed = self.first_embed(metacritic_score=81, description="공포의  진정한\n의미를 체험하세요.")
        self.assertEqual(embed["description"], "Epic · MC 81\n공포의 진정한 의미를 체험하세요.")

    def test_게임_소개가_길면_잘라서_말줄임표를_붙인다(self):
        embed = self.first_embed(description="가" * 500)
        intro = embed["description"].split("\n", 1)[1]
        self.assertEqual((len(intro), intro[-1]), (logic.DISCORD_INTRO_LIMIT, "…"))

    def test_Steam_소개에_섞인_HTML_문자는_풀어서_쓴다(self):
        embed = self.first_embed(description="Fight &amp; survive &quot;now&quot;")
        self.assertEqual(embed["description"], 'Epic\nFight & survive "now"')

    def test_소개의_마크다운_문자는_그대로_보이도록_이스케이프한다(self):
        embed = self.first_embed(description="[무료](https://evil.example) *굵게* _기울임_ ||가림|| `코드` # 제목 > 인용 ~~취소~~ a\\b")
        intro = embed["description"].split("\n", 1)[1]
        self.assertEqual(intro, "\\[무료\\](https://evil.example) \\*굵게\\* \\_기울임\\_ \\|\\|가림\\|\\| \\`코드\\` \\# 제목 \\> 인용 \\~\\~취소\\~\\~ a\\\\b")

    def test_이스케이프해도_소개_길이는_한도를_넘지_않고_이스케이프가_끊기지_않는다(self):
        intro = self.first_embed(description="*" * 500)["description"].split("\n", 1)[1]
        self.assertLessEqual(len(intro), logic.DISCORD_INTRO_LIMIT)
        body = intro[:-1]
        self.assertEqual(len(body) - len(body.rstrip("\\")) , 0)
        self.assertEqual(body.replace("\\*", ""), "")

    def test_긴_제목과_긴_소개_열_개도_임베드_합계가_6000자를_넘지_않는다(self):
        items = [base.game(f"g{i}", title="T" * 400, platform="epic") for i in range(10)]
        for item in items:
            item.update(description="*" * 500, store_url="https://store.example/" + "p" * 200)
        self.notify(items)
        embeds = self.poster.posts[0][1]["embeds"]
        total = sum(len(e["title"]) + len(e.get("description", "")) for e in embeds)
        self.assertLessEqual(total, 6000)
        # 소개를 넣으면 한도를 넘으므로 소개 없이 보낸다
        self.assertTrue(all("\\*" not in e.get("description", "") for e in embeds))

    def test_게임_소개가_없으면_정보_줄만_쓴다(self):
        self.assertEqual(self.first_embed(description="")["description"], "Epic")

    def test_본문에는_게임_주소를_쓰지_않아_자동_미리보기가_따로_생기지_않는다(self):
        self.notify(games(3))
        content = self.poster.posts[0][1]["content"]
        self.assertNotIn("http", content)

    def test_제목이_256자를_넘으면_줄이고_주소가_http가_아니면_링크를_빼며_멘션은_막는다(self):
        item = base.game("a", title="L" * 500, platform="epic")
        item["store_url"] = "ftp://bad"
        self.notify([item])
        body = self.poster.posts[0][1]
        self.assertLessEqual(len(body["embeds"][0]["title"]), 256)
        self.assertNotIn("url", body["embeds"][0])
        self.assertEqual(body["allowed_mentions"], {"parse": []})

    def test_같은_주소의_게임이_한_메시지에_여러_개면_첫_카드에만_제목_링크를_걸고_나머지는_설명에_링크를_넣는다(self):
        # Given: 게임 링크를 못 찾아 같은 공통 주소를 가진 게임 두 개와 다른 주소의 게임 하나
        shared = "https://freebies.indiegala.com/"
        items = [base.game("a", platform="indiegala"), base.game("b", platform="indiegala"), base.game("c")]
        items[0]["store_url"] = items[1]["store_url"] = shared
        self.notify(items)
        # Then: 같은 주소는 한 번만 쓰고, 다른 주소는 그대로 쓴다(디스코드가 같은 주소의 카드를 합치지 않게)
        urls = [embed.get("url") for embed in self.poster.posts[0][1]["embeds"]]
        self.assertEqual(urls, [shared, None, "https://store.example/app/c"])
        # And: 링크를 뺀 카드도 누를 곳이 남도록 설명에 주소를 적는다
        descriptions = [embed["description"] for embed in self.poster.posts[0][1]["embeds"]]
        self.assertNotIn(shared, descriptions[0])
        self.assertIn(f"[스토어 열기]({shared})", descriptions[1])
        self.assertNotIn("스토어 열기", descriptions[2])

    def test_임베드_합계가_6000자를_넘지_않는다(self):
        self.notify([base.game(f"g{i}", title="T" * 400, platform="epic") for i in range(10)])
        embeds = self.poster.posts[0][1]["embeds"]
        total = sum(len(e["title"]) + len(e.get("description", "")) for e in embeds)
        self.assertLessEqual(total, 6000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
