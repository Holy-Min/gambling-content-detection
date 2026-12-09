import asyncio
from pathlib import Path

from crawler.explore import run_explore, select_candidates
from crawler.seeds import read_keywords, read_rows, write_rows
from tests.conftest import fast_settings


def make_seeds(tmp_path, candidates):
    sd = tmp_path / "seeds"; sd.mkdir()
    write_rows(sd / "candidates.csv", candidates)
    (sd / "keywords.txt").write_text("토토사이트\n", encoding="utf-8")
    (sd / "community_lists.csv").write_text("url,source,added_at,note\n", encoding="utf-8")
    (sd / "blocklist.txt").write_text("", encoding="utf-8")
    return sd


def cand(url, added_at="2026-10-19", note="unverified", source="search:a"):
    return {"url": url, "source": source, "added_at": added_at, "note": note}


def test_select_candidates_filters_unverified_newest_first(tmp_path):
    sd = make_seeds(tmp_path, [cand("https://old.com/", "2026-10-01"), cand("https://done.com/", "2026-10-05", note="→ gambling.csv (검토)"),
                               cand("https://new.com/"), cand("https://www.new.com/dup"), cand("https://bad.com/")])
    got = select_candidates(sd / "candidates.csv", max_n=5, blocklist={"bad.com"})
    assert [s.url for s in got] == ["https://new.com/", "https://old.com/"]
    assert [s.url for s in select_candidates(sd / "candidates.csv", max_n=1)] == ["https://new.com/"]
    assert select_candidates(tmp_path / "missing.csv", max_n=5) == []


async def test_run_explore_precaptures_suggests_and_registers_community(site, tmp_path):
    settings = fast_settings(tmp_path)
    sd = make_seeds(tmp_path, [cand(site + "/community.html", source="search:먹튀검증")])
    out = tmp_path / "out" / "2026-10-20"
    res = await run_explore(settings, seeds_dir=sd, out_dir=out, today="2026-10-20")
    assert res.precaptured == 1 and res.timed_out is False and res.capture_summary["ok"] == 2
    r = res.review_rows[0]
    assert r.domain == "127.0.0.1" and r.status == "ok" and r.suggested == "community" and "many_ext" in r.signals
    assert Path(r.review_dir).is_dir() and Path(r.review_dir).parent.name == "candidate" and Path(r.review_dir).parent.parent == settings.review_root
    assert res.auto_communities == ["127.0.0.1"]
    comm = read_rows(sd / "community_lists.csv")
    assert comm[0] == {"url": site + "/community.html", "source": "auto:2026-10-20", "added_at": "2026-10-20", "note": "자동 등록(미검토)"}
    assert read_rows(sd / "candidates.csv")[0]["note"] == "review: 2026-10-20"
    assert res.review_csv == out / "review.csv" and (out / "review.csv").read_text(encoding="utf-8").count("\n") == 2
    assert not (settings.out_root / "index.jsonl").exists()   # 본 데이터셋은 건드리지 않는다
    res2 = await run_explore(settings, seeds_dir=sd, out_dir=tmp_path / "out" / "2026-10-21", today="2026-10-21")
    assert res2.precaptured == 0 and res2.review_rows == [] and (tmp_path / "out" / "2026-10-21" / "review.csv").exists()


async def test_run_explore_suggests_gambling_and_expands_keywords(site, tmp_path):
    settings = fast_settings(tmp_path)
    sd = make_seeds(tmp_path, [cand(site + "/", source="search:토토사이트")])
    res = await run_explore(settings, seeds_dir=sd, out_dir=tmp_path / "out" / "d", today="2026-10-20")
    r = res.review_rows[0]
    assert r.suggested == "gambling" and {"deposit_page", "menu_terms"} <= set(r.signals) and res.auto_communities == []
    assert res.keywords_added == ["도박 사이트"] and res.keywords_retired == []      # 제목 "테스트 도박 사이트" 에서
    assert read_keywords(sd / "keywords_auto.txt") == ["도박 사이트"]
    assert (sd / "explore_state.json").exists()


async def test_run_explore_budget_already_spent_skips_capture_but_writes_review(site, tmp_path):
    settings = fast_settings(tmp_path)
    sd = make_seeds(tmp_path, [cand(site + "/")])
    out = tmp_path / "out" / "t"
    res = await run_explore(settings, seeds_dir=sd, out_dir=out, today="2026-10-20", budget_sec=0.0)
    assert res.timed_out is True and res.capture_summary["skipped_deadline"] == 1 and res.capture_summary["ok"] == 0
    assert res.precaptured == 0 and res.review_rows == [] and (out / "review.csv").exists()
    assert read_rows(sd / "candidates.csv")[0]["note"] == "unverified"   # 마감에 못 간 후보는 다음 밤에 다시 고른다


async def test_run_explore_merges_into_existing_review_csv(site, tmp_path):
    from crawler.review import ReviewRow, read_review_csv, write_review_csv
    settings = fast_settings(tmp_path)
    sd = make_seeds(tmp_path, [cand(site + "/", source="search:토토사이트")])
    out = tmp_path / "out" / "d"; out.mkdir(parents=True)
    keep = tmp_path / "pending"; keep.mkdir()
    write_review_csv(out / "review.csv", [ReviewRow(domain="ext.example", url="https://ext.example/", title="t", status="ok",
                                                    verdict="exclude", review_dir=str(keep))])
    res = await run_explore(settings, seeds_dir=sd, out_dir=out, today="2026-10-20")
    got = read_review_csv(out / "review.csv")
    assert [r.domain for r in got] == ["ext.example", res.review_rows[0].domain]
    assert got[0].verdict == "exclude"


def _sel_csv(tmp_path, normal, gambling):
    rows = [cand(f"https://n{i}.com/", f"2026-10-{10 + i % 9:02d}", source="search-normal:x") for i in range(normal)]
    rows += [cand(f"https://g{i}.com/", f"2026-10-{10 + i % 9:02d}", source="search:y") for i in range(gambling)]
    return make_seeds(tmp_path, rows) / "candidates.csv"


def _split(got):
    return [s.source.startswith("search-normal:") for s in got]


def test_select_candidates_quota(tmp_path):
    got = select_candidates(_sel_csv(tmp_path, 20, 50), max_n=40, max_normal=15)
    assert len(got) == 40 and _split(got) == [False] * 25 + [True] * 15


def test_select_candidates_normal_short(tmp_path):
    got = select_candidates(_sel_csv(tmp_path, 3, 50), max_n=40, max_normal=15)
    assert _split(got) == [False] * 37 + [True] * 3


def test_select_candidates_gambling_short(tmp_path):
    got = select_candidates(_sel_csv(tmp_path, 20, 10), max_n=40, max_normal=15)
    assert _split(got) == [False] * 10 + [True] * 15


def test_select_candidates_no_normal_same_as_before(tmp_path):
    csv_path = _sel_csv(tmp_path, 0, 30)
    assert select_candidates(csv_path, 10, max_normal=15) == select_candidates(csv_path, 10, max_normal=0) == select_candidates(csv_path, 10)


def test_select_candidates_default_ignores_track(tmp_path):
    sd = make_seeds(tmp_path, [cand("https://g.com/", "2026-10-01"), cand("https://n.com/", "2026-10-09", source="search-normal:x"),
                               cand("https://g2.com/", "2026-10-05")])
    got = select_candidates(sd / "candidates.csv", max_n=3)
    assert [s.url for s in got] == ["https://n.com/", "https://g2.com/", "https://g.com/"]


def test_select_candidates_same_domain_both_tracks(tmp_path):
    sd = make_seeds(tmp_path, [cand("https://both.com/a", "2026-10-09", source="search:y"),
                               cand("https://www.both.com/b", "2026-10-01", source="search-normal:x"),
                               cand("https://other.com/", "2026-10-02")])
    got = select_candidates(sd / "candidates.csv", max_n=10, max_normal=5)
    assert [(s.url, s.source) for s in got] == [("https://other.com/", "search:a"), ("https://www.both.com/b", "search-normal:x")]


async def test_run_explore_excludes_normal_titles_from_keywords(site, tmp_path):
    settings = fast_settings(tmp_path)
    sd = make_seeds(tmp_path, [cand(site + "/", source="search-normal:게임 캐시 충전")])
    res = await run_explore(settings, seeds_dir=sd, out_dir=tmp_path / "out" / "d", today="2026-10-20")
    assert res.precaptured == 1 and res.precaptured_normal == 1
    assert "normal_track" in res.review_rows[0].signals
    assert res.keywords_added == [] and read_keywords(sd / "keywords_auto.txt") == []   # 같은 페이지가 도박 출처면 "도박 사이트" 가 들어간다


def _record_then_hang(recorded_domains):
    """precapture 대역: 일부 도메인만 review 저장소에 기록한 뒤 끝나지 않는다(멈춘 run_capture 흉내)."""
    async def fake(settings, seeds, store, budget_sec=None):
        from crawler import capture as cap
        from crawler.config import CANDIDATE_LABEL
        for s in seeds:
            d = cap.registrable_domain(s.url)
            if d in recorded_domains:
                m = cap._empty_meta(label=CANDIDATE_LABEL, seed_source=s.source, url=s.url, domain=d, store=store, idx=0, settings=settings)
                m["status"] = "ok"; m["title"] = "t"
                store.record(m)
        await asyncio.Event().wait()
    return fake


async def test_run_explore_cancelled_capture_still_writes_review_and_reraises(tmp_path, monkeypatch):
    from crawler import explore
    from crawler.explore import ExploreResult
    monkeypatch.setattr(explore, "precapture", _record_then_hang({"done.example"}))
    settings = fast_settings(tmp_path)
    sd = make_seeds(tmp_path, [cand("http://done.example/"), cand("http://none.example/")])
    out = tmp_path / "out" / "c"
    res = ExploreResult()
    try:
        await asyncio.wait_for(run_explore(settings, seeds_dir=sd, out_dir=out, today="2026-12-09", result=res), timeout=0.3)
        raised = False
    except asyncio.TimeoutError:
        raised = True   # 취소가 삼켜지지 않고 wait_for 까지 전달된다
    assert raised and res.timed_out is True
    assert res.precaptured == 1 and [r.domain for r in res.review_rows] == ["done.example"]
    assert (out / "review.csv").read_text(encoding="utf-8").count("\n") == 2
    notes = {r["url"]: r["note"] for r in read_rows(sd / "candidates.csv")}
    assert notes == {"http://done.example/": "review: 2026-12-09", "http://none.example/": "unverified"}


async def test_run_explore_capture_exception_still_finishes_post_steps(tmp_path, monkeypatch):
    from crawler import explore
    async def boom(settings, seeds, store, budget_sec=None):
        raise RuntimeError("capture broke")
    monkeypatch.setattr(explore, "precapture", boom)
    sd = make_seeds(tmp_path, [cand("http://a.example/")])
    res = await run_explore(fast_settings(tmp_path), seeds_dir=sd, out_dir=tmp_path / "out" / "e", today="2026-12-09")
    assert res.timed_out is True and "capture broke" in res.capture_error and (tmp_path / "out" / "e" / "review.csv").exists()
