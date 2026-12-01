#!/usr/bin/env python3
"""content/announcements.json の見張り番。

お知らせはアプリの審査を通さずに届く。つまり、ここを壊すと
そのまま利用者の画面に出る。公開前に必ずこれを通す。

  python3 tools/check_notices.py                       確かめる
  python3 tools/check_notices.py --as 1.1.0            その版の人に何が出るか
  python3 tools/check_notices.py --as 1.1.0 --on 2026-10-15   その日に何が出るか
  python3 tools/check_notices.py --allow-stop          起動を止める配信を通す
  python3 tools/check_notices.py --offline             配信中のものを見に行かない
  python3 tools/check_notices.py --selftest            見張り自身を確かめる

この JSON は3つのものを運ぶ:

  announcements  ベルに入る「あとで読めばいいこと」
  notice         ホームの帯。「いま知る必要があること」を1件だけ
  appStatus      更新のうながし (帯 / 起動を止める)

決めごと:
  - お知らせは「出す日」の日付で出す。アプリのバッジ (ベルの赤い点) は
    利用者がその版を初めて起動した日以降のお知らせだけを数えるので、
    過去の日付で足すと、誰のベルにも点がつかない
  - version は中身を変えるたびに上げる。上げないと、すでに新しい版を
    受け取った端末が古い版を拾い直さない (アプリ側で弾いている)
  - 新機能の案内には minAppVersion を必ず書く。書かないと、
    まだ古い版の人に「◯◯ができます」が届く。開いても、無い
  - 1リリースにつき1件まで。ベルの点の値打ちを下げない
  - 帯 (notice) には publishUntil を必ず書く。消し忘れると常設の飾りになる
  - appStatus.minimumSupported は **起動を止める**。--allow-stop なしでは通らない
  - **出す日が来たものは、出ていること。**2026-11 に、1.1.7 と 1.1.8 の
    おしらせが3週間ぶん出ていなかった。手元では緑のまま、誰にも届いていない。
    わざと止めるなら、その件に hold: "理由" を書く
"""
import argparse, json, re, sys, datetime, pathlib

SRC = pathlib.Path(__file__).resolve().parent.parent / "content" / "announcements.json"
LIMITS = {"title": 40, "body": 160}
DATE_KEYS = ("dateString", "publishFrom", "publishUntil")
VERSION_KEYS = ("minAppVersion", "maxAppVersion")
KNOWN = {"id", "emoji", "title", "body", "link", "hold"} | set(DATE_KEYS) | set(VERSION_KEYS)
LIVE_URL = "https://wandary.jp/content/announcements.json"
KNOWN_TOP = {"version", "announcements", "notice", "appStatus"}
KNOWN_STATUS = {"recommended", "minimumSupported", "reason", "storeURL"}
VERSION_RE = r"\d+(\.\d+){1,2}"


def vtuple(v):
    return tuple(int(x) for x in v.split("."))


def visible(a, app_version, today):
    """アプリの Announcement.isVisible と同じ判定。片方だけ直すと意味がない"""
    if a.get("publishFrom") and today < a["publishFrom"]:
        return False
    if a.get("publishUntil") and today > a["publishUntil"]:
        return False
    if a.get("minAppVersion") and vtuple(app_version) < vtuple(a["minAppVersion"]):
        return False
    if a.get("maxAppVersion") and vtuple(app_version) > vtuple(a["maxAppVersion"]):
        return False
    return True


def level(status, app_version):
    """アプリの AppStatus.level と同じ判定。強いほうが勝つ"""
    lo = status.get("minimumSupported")
    if lo and vtuple(app_version) < vtuple(lo):
        return "require"
    rec = status.get("recommended")
    if rec and vtuple(app_version) < vtuple(rec):
        return "recommend"
    return "none"


def check_item(a, where, iso, require_until=False):
    """お知らせ1件ぶん。帯 (notice) も同じ形なので同じ関所を通す"""
    errors, warnings = [], []

    for key in ("id", "dateString", "emoji", "title", "body"):
        if not a.get(key):
            errors.append(f"{where}: {key} がありません")

    for key in a:
        if key not in KNOWN:
            errors.append(f"{where}: 知らない項目 {key} (アプリは読み飛ばします)")

    for key in DATE_KEYS:
        raw = a.get(key)
        if raw and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            errors.append(f"{where}: {key} は YYYY-MM-DD で書きます ({raw})")
    for key in VERSION_KEYS:
        raw = a.get(key)
        if raw and not re.fullmatch(VERSION_RE, raw):
            errors.append(f"{where}: {key} は 1.2.0 の形で書きます ({raw})")

    if errors:
        return errors, warnings

    start = a.get("publishFrom")
    end = a.get("publishUntil")
    if start and end and end < start:
        errors.append(f"{where}: publishUntil が publishFrom より前です")
    if start and a["dateString"] != start:
        warnings.append(
            f"{where}: 予約公開の日付と表示の日付が違います "
            f"(出るのは {start}、画面に出る日付は {a['dateString']})"
        )
    if not start and a["dateString"] > iso:
        errors.append(
            f"{where}: 未来の日付です ({a['dateString']})。"
            "先の日に出すなら publishFrom を書きます"
        )
    if end and end < iso:
        warnings.append(f"{where}: 公開期間が終わっています ({end})。消してよいはずです")
    if require_until and not end:
        errors.append(
            f"{where}: 帯には publishUntil を書きます。"
            "消し忘れると、いつまでもホームの上に居座ります"
        )

    lo, hi = a.get("minAppVersion"), a.get("maxAppVersion")
    if lo and hi and vtuple(hi) < vtuple(lo):
        errors.append(f"{where}: maxAppVersion が minAppVersion より前です。誰にも出ません")

    for key, limit in LIMITS.items():
        if len(a.get(key, "")) > limit:
            warnings.append(f"{where}: {key} が{limit}文字を超えています ({len(a[key])}文字)")

    link = a.get("link")
    if link and not link.startswith("https://"):
        errors.append(f"{where}: link は https:// で始めます ({link})")

    return errors, warnings


def check_status(st, allow_stop):
    """更新のうながし。**ここだけは、通したくないほうが既定**"""
    errors, warnings = [], []
    where = "appStatus"

    if not isinstance(st, dict):
        return [f"{where}: 形が違います (辞書で書きます)"], warnings

    for key in st:
        if key not in KNOWN_STATUS:
            errors.append(f"{where}: 知らない項目 {key} (アプリは読み飛ばします)")

    for key in ("recommended", "minimumSupported"):
        raw = st.get(key)
        if raw and not re.fullmatch(VERSION_RE, raw):
            errors.append(f"{where}.{key} は 1.2.0 の形で書きます ({raw})")
    if errors:
        return errors, warnings

    rec, lo = st.get("recommended"), st.get("minimumSupported")

    if not rec and not lo:
        warnings.append(f"{where}: 何も書かれていません。誰にもうながしません")
    if (rec or lo) and not st.get("reason"):
        errors.append(
            f"{where}: reason を書きます。"
            "なぜ更新してほしいのかが無いと、ただの催促になります"
        )
    if st.get("reason") and len(st["reason"]) > 80:
        warnings.append(f"{where}.reason が80文字を超えています ({len(st['reason'])}文字)")
    if lo and rec and vtuple(lo) > vtuple(rec):
        errors.append(
            f"{where}: minimumSupported ({lo}) が recommended ({rec}) より新しいです。"
            "止めた人の行き先が、まだ出ていない版になります"
        )
    url = st.get("storeURL")
    if url and not url.startswith("https://"):
        errors.append(f"{where}.storeURL は https:// で始めます ({url})")

    if lo and not allow_stop:
        errors.append(
            f"{where}.minimumSupported が書かれています。"
            f"{lo} より古い人は**アプリを開いても止まります**。"
            "本当に出すなら --allow-stop を付けてください "
            "(使ってよい条件は petdiary/docs/10-お知らせの配信.md)"
        )
    return errors, warnings


def check(items, data, today, allow_stop=False):
    """today は datetime.date"""
    iso = today.isoformat()
    errors, warnings = [], []

    if not isinstance(data.get("version"), int) or data["version"] < 1:
        errors.append("version が整数ではありません")
    if not items:
        errors.append("お知らせが空です (アプリが空の配信を弾くので、届きません)")
    for key in data:
        if key not in KNOWN_TOP:
            errors.append(f"知らない項目 {key} (アプリは読み飛ばします)")

    seen = set()
    for i, a in enumerate(items):
        where = f"[{i}] {a.get('id', '(id なし)')}"
        if a.get("id") in seen:
            errors.append(f"{where}: id が重複しています")
        seen.add(a.get("id"))
        e, w = check_item(a, where, iso)
        errors += e
        warnings += w

    if "notice" in data and data["notice"] is not None:
        n = data["notice"]
        if not isinstance(n, dict):
            errors.append("notice: 形が違います (1件だけ、辞書で書きます)")
        else:
            e, w = check_item(n, f"notice {n.get('id', '(id なし)')}", iso, require_until=True)
            errors += e
            warnings += w
            if n.get("id") in seen:
                warnings.append(
                    "notice: ベルのお知らせと同じ id です。"
                    "同じことを2か所で言っています"
                )

    if "appStatus" in data and data["appStatus"] is not None:
        e, w = check_status(data["appStatus"], allow_stop)
        errors += e
        warnings += w

    order = [a.get("dateString", "") for a in items]
    if order != sorted(order, reverse=True):
        warnings.append("新しい順に並んでいません (アプリ側で並べ替えるので表示は崩れません)")

    live = [a for a in items if not a.get("publishFrom", "") > iso]
    newest = max((a["dateString"] for a in live), default="")
    if newest and newest < (today - datetime.timedelta(days=1)).isoformat():
        warnings.append(
            f"いちばん新しいお知らせが {newest} です。"
            "きょう公開するなら、その日付に直さないとベルに点がつきません"
        )
    return errors, warnings


def due(a, iso):
    """その件の「出す日」が、もう来ているか"""
    start = a.get("publishFrom") or a.get("dateString") or ""
    end = a.get("publishUntil")
    if end and end < iso:          # 期間が終わったものは、もう出さなくてよい
        return False
    return bool(start) and start <= iso


def check_published(items, local_version, live, iso):
    """**出す日が来たものが、本当に配信されているか。**

    2026-11 に、1.1.7 と 1.1.8 のおしらせが3週間ぶん出ていなかった。
    手元の検査は全部緑だった。**手元を見ているだけでは、出し忘れは見えない。**

    live は配信中の JSON (辞書)。見に行けなかったときは None。
    """
    errors, warnings = [], []

    if live is None:
        warnings.append(
            "配信中のものを見に行けませんでした。**出し忘れの見張りは働いていません。**"
            "ネットにつないで、もう一度流してください"
        )
        return errors, warnings

    live_ids = {a.get("id") for a in live.get("announcements") or []}
    live_version = live.get("version")

    if isinstance(live_version, int) and live_version > local_version:
        errors.append(
            f"配信中が version {live_version}、手元が {local_version} です。"
            "**手元が古い。**先に git pull してください"
        )
        return errors, warnings

    missing, held = [], []
    for a in items:
        if a.get("id") in live_ids or not due(a, iso):
            continue
        (held if a.get("hold") else missing).append(a)

    for a in held:
        warnings.append(
            f"{a['id']}: 出す日 ({a.get('publishFrom') or a['dateString']}) は過ぎていますが、"
            f"**わざと止めています** — {a['hold']}。出すときは hold を消します"
        )

    if missing:
        names = "\n    ".join(
            f"{a['id']} ({a.get('publishFrom') or a['dateString']}) {a.get('title','')}"
            for a in missing
        )
        errors.append(
            "**出す日が来ているのに、配信されていません:**\n    " + names +
            "\n  手元では緑でも、誰にも届いていません。"
            "git push してください。わざと止めるなら hold に理由を書きます"
        )
    elif isinstance(live_version, int) and live_version < local_version:
        warnings.append(
            f"手元が version {local_version}、配信中が {live_version} です。"
            "出す日が来ていないものだけの差なら、このままで構いません"
        )
    return errors, warnings


def fetch_live(timeout=8):
    """配信中の announcements.json。見に行けなければ None"""
    import urllib.request
    try:
        with urllib.request.urlopen(LIVE_URL, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def selftest():
    """**見張り自身が、ちゃんと赤くなるか。**

    出し忘れを見張るものが黙っていたら、見張っていないのと同じ
    """
    iso = "2026-12-01"
    def one(**kw):
        a = {"id": "x", "dateString": "2026-11-11", "title": "て"}
        a.update(kw); return a

    cases = [
        ("出す日が来たのに配信されていない → 赤",
         [one()], 13, {"version": 9, "announcements": []}, True, False),
        ("配信されている → 緑",
         [one()], 13, {"version": 13, "announcements": [{"id": "x"}]}, False, False),
        ("まだ出す日が来ていない → 緑（注意だけ）",
         [one(dateString="2026-12-25")], 13, {"version": 9, "announcements": []}, False, True),
        ("わざと止めている → 赤くしない（注意）",
         [one(hold="審査の承認待ち")], 13, {"version": 9, "announcements": []}, False, True),
        ("期間が終わっている → 出さなくてよい",
         [one(publishUntil="2026-11-20")], 13, {"version": 9, "announcements": []}, False, False),
        ("手元が古い → 赤",
         [one()], 9, {"version": 13, "announcements": [{"id": "x"}]}, True, False),
        ("見に行けなかった → 赤くしない（注意）",
         [one()], 13, None, False, True),
    ]
    ok = True
    for name, items, ver, live, want_err, want_warn in cases:
        e, w = check_published(items, ver, live, iso)
        got = (bool(e), bool(w))
        hit = got[0] == want_err and (not want_warn or got[1])
        print(("  OK   " if hit else "  ちがう ") + name
              + ("" if hit else f"  → エラー{len(e)}件 / 注意{len(w)}件"))
        ok = ok and hit
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--as", dest="version", help="この版の人として見る (例: 1.1.0)")
    ap.add_argument("--on", dest="date", help="この日として見る (例: 2026-10-15)")
    ap.add_argument("--allow-stop", action="store_true",
                    help="起動を止める配信 (appStatus.minimumSupported) を通す")
    ap.add_argument("--offline", action="store_true",
                    help="配信中のものを見に行かない (出し忘れの見張りは働きません)")
    ap.add_argument("--selftest", action="store_true",
                    help="見張り自身が赤くなるか確かめる")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    today = datetime.date.fromisoformat(args.date) if args.date else datetime.date.today()
    data = json.loads(SRC.read_text(encoding="utf-8"))
    items = data.get("announcements") or []

    errors, warnings = check(items, data, today, allow_stop=args.allow_stop)

    # **手元を見ているだけでは、出し忘れは見えない。**配信中のものと突き合わせる。
    # --as / --on は「もし」を見るための道具なので、そのときは突き合わせない
    if not args.offline and not args.version and not args.date:
        e, w = check_published(items, data.get("version"), fetch_live(), today.isoformat())
        errors += e
        warnings += w

    for w in warnings:
        print(f"注意: {w}")
    for e in errors:
        print(f"エラー: {e}")
    if errors:
        return 1

    if args.version:
        iso = today.isoformat()
        print(f"\n— {args.version} の人が {today} に見るもの —")
        shown = [a for a in items if visible(a, args.version, iso)]
        for a in shown:
            print(f"  {a['emoji']} {a['title']}  ({a['dateString']})")
        for a in items:
            if a not in shown:
                why = []
                if a.get("minAppVersion") and vtuple(args.version) < vtuple(a["minAppVersion"]):
                    print(f"  – {a['title'][:24]}… : {a['minAppVersion']} 以上の人にだけ")
                    continue
                if a.get("maxAppVersion") and vtuple(args.version) > vtuple(a["maxAppVersion"]):
                    print(f"  – {a['title'][:24]}… : {a['maxAppVersion']} 以下の人にだけ")
                    continue
                if a.get("publishFrom", "") > iso:
                    why.append(f"{a['publishFrom']} から")
                if a.get("publishUntil", "9999") < iso:
                    why.append(f"{a['publishUntil']} で終了")
                print(f"  – {a['title'][:24]}… : {' / '.join(why)}")
        if not shown:
            print("  (何も出ません)")

        n = data.get("notice")
        print("\n— ホームの帯 —")
        if n and visible(n, args.version, iso):
            print(f"  {n.get('emoji', '')} {n.get('title', '')}")
        else:
            print("  (出ません)")

        st = data.get("appStatus") or {}
        lv = level(st, args.version)
        print("\n— 更新のうながし —")
        print({"none": "  (出ません)",
               "recommend": f"  閉じられる帯: {st.get('reason', '')}",
               "require": f"  **起動を止めます**: {st.get('reason', '')}"}[lv])
        return 0

    extras = []
    if data.get("notice"):
        extras.append("帯1件")
    st = data.get("appStatus") or {}
    if st.get("minimumSupported"):
        extras.append(f"**起動を止める** ({st['minimumSupported']} 未満)")
    elif st.get("recommended"):
        extras.append(f"更新の帯 ({st['recommended']} 未満)")
    tail = " / " + " / ".join(extras) if extras else ""
    print(f"お知らせ {len(items)}件 / version {data['version']}{tail} — 問題ありません")
    return 0


if __name__ == "__main__":
    sys.exit(main())
