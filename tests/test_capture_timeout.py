"""run_capture 의 도메인 단위 상한·close 상한 시험 (브라우저는 가짜로 대체)."""
import asyncio
from contextlib import asynccontextmanager

from crawler import capture as cap
from crawler.seeds import Seed
from crawler.store import Store
from tests.conftest import fast_settings


class FakeContext:
    def __init__(self, hang_close=False):
        self.hang_close = hang_close

    async def close(self):
        if self.hang_close:
            await asyncio.Event().wait()


class FakeBrowser:
    async def close(self):
        pass


def install_fakes(monkeypatch, *, hang_domain="hang.example", hang_close=False):
    @asynccontextmanager
    async def fake_pw():
        yield object()

    async def fake_open(pw):
        return FakeBrowser()

    async def fake_ctx(pw, browser, settings):
        return FakeContext(hang_close)

    async def fake_domain(context, seed, *, label, settings, store, deadline=None, sink=None):
        domain = cap.registrable_domain(seed.url)
        meta = cap._empty_meta(label=label, seed_source=seed.source, url=seed.url, domain=domain, store=store, idx=0, settings=settings)
        meta["status"] = "ok"
        store.record(meta)
        if sink is not None:
            sink.append(meta)
        if domain == hang_domain:
            await asyncio.Event().wait()   # 끝나지 않는 await 흉내
        return [meta], [], {"menu_clicks": 0, "menu_captures": 0, "skipped_blocked": 0, "deadline_hit": 0}

    monkeypatch.setattr(cap, "async_playwright", fake_pw)
    monkeypatch.setattr(cap, "open_browser", fake_open)
    monkeypatch.setattr(cap, "new_context", fake_ctx)
    monkeypatch.setattr(cap, "capture_domain", fake_domain)


def seeds(*domains):
    return [Seed(url=f"http://{d}/", source="test", added_at="2026-12-09") for d in domains]


async def test_domain_timeout_gives_up_only_hung_domain(tmp_path, monkeypatch):
    install_fakes(monkeypatch)
    settings = fast_settings(tmp_path)
    settings.domain_timeout_sec = 0.1
    settings.close_timeout_sec = 0.1
    store = Store(settings.out_root, settings.salt)
    summary = await asyncio.wait_for(cap.run_capture(settings, seeds("hang.example", "fine.example"), label="normal", store=store), timeout=10)
    assert summary["domain_timeouts"] == 1
    assert summary["domains"] == 1            # 정상 도메인만 완료로 센다
    assert summary["ok"] == 2                  # 포기한 도메인의 기록 1행 + 정상 1행
    assert {r["domain"] for r in store.load_index()} == {"hang.example", "fine.example"}


async def test_close_hang_does_not_block_run_capture(tmp_path, monkeypatch):
    install_fakes(monkeypatch, hang_domain="none", hang_close=True)
    settings = fast_settings(tmp_path)
    settings.close_timeout_sec = 0.1
    summary = await asyncio.wait_for(cap.run_capture(settings, seeds("fine.example"), label="normal"), timeout=10)
    assert summary["ok"] == 1 and summary["domains"] == 1 and summary["close_timeouts"] == 1
