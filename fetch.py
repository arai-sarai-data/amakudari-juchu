"""天下り先の受注額：内閣人事局が公表する国家公務員（管理職）の再就職届出と、
調達ポータルの落札実績オープンデータを、会社名でつなぐ。個人の氏名は出力しない。"""
import io
import re
import unicodedata
from collections import Counter, defaultdict

import pandas as pd

from lib import oc, pportal

INDEX = "https://www.cas.go.jp/jp/gaiyou/jimu/jinjikyoku/saishushokukouhyo.html"
YEARS = 11

# 府省名 → 調達ポータルの府省コードの先頭文字（同じ府省グループ）
GROUP_NAME = {"A": "衆議院", "B": "参議院", "C": "国立国会図書館", "D": "最高裁判所", "E": "会計検査院", "F": "人事院", "G": "内閣官房",
              "H": "内閣法制局", "J": "内閣府・警察庁・金融庁など", "K": "総務省", "L": "法務省", "M": "外務省", "N": "財務省",
              "O": "文部科学省", "P": "厚生労働省", "Q": "農林水産省", "R": "経済産業省", "S": "国土交通省", "T": "環境省",
              "U": "防衛省", "V": "復興庁", "W": "デジタル庁", "X": "防災庁"}
# 地方の出先機関など、官職名に府省名が出ないもの
REGIONAL = [("地方整備局|運輸局|航空局|気象|海上保安|観光庁|国土地理院|北海道開発局|地方航空", "S"), ("財務局|国税|税関|造幣|印刷局", "N"),
            ("農政局|森林管理|林野庁|水産庁|植物防疫|動物検疫", "Q"), ("経済産業局|特許庁|中小企業庁|資源エネルギー庁|産業保安", "R"),
            ("労働局|厚生局|検疫所|労働基準", "P"), ("防衛局|自衛隊|防衛装備庁|陸上幕僚|海上幕僚|航空幕僚|統合幕僚", "U"),
            ("法務局|検察|矯正|入国管理|出入国|公安調査|刑務所", "L"), ("警察|管区警察局|金融庁|消費者庁|宮内庁|公正取引", "J"),
            ("総合通信局|消防庁|統計局", "K"), ("文化庁|スポーツ庁", "O"), ("地方環境事務所|原子力規制", "T"), ("会計検査院", "E"),
            ("人事院", "F"), ("内閣官房", "G"), ("内閣法制局", "H"), ("復興", "V"), ("デジタル庁", "W"), ("こども家庭庁", "J")]


def group_of(text):
    t = unicodedata.normalize("NFKC", str(text))
    best = None
    for code, name in pportal.CODES["ministries"].items():
        if name and name in t and (best is None or len(name) > len(best[1])):
            best = (code[0], name)
    if best:
        return best[0]
    for pat, g in REGIONAL:
        if re.search(pat, t):
            return g
    return None


def report_files():
    pages = [u for u in oc.links(INDEX, r"jinjikyoku/.+\.html$") if re.search(r"106-25|houkoku", u)]
    oc.check(len(pages) >= 8, "再就職状況の報告ページが見つかりません(%d)" % len(pages))
    files = []
    for p in pages:
        if "●" in p:
            continue
        try:
            an = oc.anchors(p, r"\.(xlsx?|pdf)$")
        except oc.DataError as e:
            oc.log("skip page", p, e)
            continue
        for u, text, before in an:
            if re.search(r"概要|区分別", text + before[-30:]):
                continue
            files.append((p, u))
    oc.check(files, "再就職の届出ファイルが見つかりません")
    return files


def cells(v):
    return "" if v is None or (isinstance(v, float) and v != v) else unicodedata.normalize("NFKC", str(v)).strip()


def rows_from_table(rows):
    """表（行のリスト）から、離職時官職・再就職先名称・地位・再就職日の列を見つけて取り出す。"""
    out, hdr, cur_min = [], None, None
    for r in rows:
        c = [cells(x) for x in r]
        joined = "".join(c)
        if hdr is None or ("再就職先" in joined and "名称" in joined and len(joined) < 200):
            if "再就職先" in joined and ("名称" in joined or "法人" in joined):
                hdr = {}
                for i, h in enumerate(c):
                    h2 = h.replace("\n", "")
                    if "官職" in h2 and "post" not in hdr:
                        hdr["post"] = i
                    elif "再就職先" in h2 and ("名称" in h2 or "法人" in h2) and "org" not in hdr:
                        hdr["org"] = i
                    elif "地位" in h2 and "pos" not in hdr:
                        hdr["pos"] = i
                    elif "再就職日" in h2 or ("再就職" in h2 and "年月日" in h2):
                        hdr["date"] = i
                    elif re.search(r"府省|機関名", h2) and "min" not in hdr:
                        hdr["min"] = i
                if "org" not in hdr:
                    hdr = None
                continue
        if hdr is None:
            continue
        nonempty = [x for x in c if x]
        if len(nonempty) == 1 and group_of(nonempty[0]) and len(nonempty[0]) < 30:
            cur_min = nonempty[0]
            continue
        org = c[hdr["org"]] if hdr["org"] < len(c) else ""
        if not org or "再就職先" in org:
            continue
        post = c[hdr["post"]] if "post" in hdr and hdr["post"] < len(c) else ""
        mn = c[hdr["min"]] if "min" in hdr and hdr["min"] < len(c) else (cur_min or "")
        out.append({"org": org.replace("\n", ""), "post": post.replace("\n", ""), "min": mn,
                    "pos": c[hdr["pos"]] if "pos" in hdr and hdr["pos"] < len(c) else "",
                    "date": c[hdr["date"]] if "date" in hdr and hdr["date"] < len(c) else ""})
    return out


def load_reemployment():
    out = []
    for page, u in report_files():
        b = oc.get(u, cache="re_" + re.sub(r"[^\w.]", "_", u.split("jinjikyoku/")[-1]))
        try:
            if u.lower().endswith(".pdf"):
                import pdfplumber
                rows = []
                with pdfplumber.open(io.BytesIO(b)) as pdf:
                    for pg in pdf.pages:
                        for t in pg.extract_tables():
                            rows += t
                got = rows_from_table(rows)
            else:
                got = []
                for name, df in pd.read_excel(io.BytesIO(b), sheet_name=None, header=None).items():
                    got += rows_from_table(df.values.tolist())
        except Exception as e:  # noqa
            oc.log("skip", u, e)
            continue
        for g in got:
            g["src"] = page
        out += got
        oc.log("file", u.rsplit("/", 1)[-1], len(got))
    oc.check(len(out) > 1000, "再就職の届出が少なすぎます(%d)" % len(out))
    return out


def run():
    re_rows = load_reemployment()
    df = pportal.load(YEARS)
    df["grp"] = df["min"].str[0]
    names = df.sort_values("date").groupby("key")["company"].last().to_dict()
    by_norm = defaultdict(Counter)
    for k, c, p in zip(df["key"], df["company"], df["price"]):
        by_norm[pportal.norm_company(c)][k] += p
    norm2key = {n: c.most_common(1)[0][0] for n, c in by_norm.items() if len(n) >= 2}
    amt = df.groupby(["key", "grp"])["price"].sum()
    tot = df.groupby("key")["price"].sum()

    comp = defaultdict(lambda: {"n": 0, "grp": Counter(), "pos": Counter(), "org": ""})
    unknown_min = 0
    for r in re_rows:
        g = group_of(r["post"]) or group_of(r["min"])
        if not g:
            unknown_min += 1
            continue
        k = norm2key.get(pportal.norm_company(r["org"]))
        if not k:
            continue
        c = comp[k]
        c["n"] += 1
        c["grp"][g] += 1
        c["pos"][re.sub(r"\s", "", r["pos"])[:12]] += 1
        c["org"] = r["org"]
    oc.log("matched companies", len(comp), "unknown ministry", unknown_min)
    oc.check(len(comp) >= 50, "落札実績と一致した会社が少なすぎます(%d)" % len(comp))
    rows = []
    for k, c in comp.items():
        g = c["grp"].most_common(1)[0][0]
        same = float(sum(amt.get((k, gg), 0) for gg in c["grp"]))
        rows.append({"company": names.get(k, c["org"]), "n": c["n"], "from": "・".join(GROUP_NAME.get(x, x) for x, _ in c["grp"].most_common(3)),
                     "same": same / 1e8, "total": float(tot.get(k, 0)) / 1e8, "share": same / float(tot.get(k, 1) or 1),
                     "pos": "・".join(p for p, _ in c["pos"].most_common(2) if p)})
    rows.sort(key=lambda x: -x["same"])
    bym = defaultdict(lambda: {"n": 0, "comp": set(), "amt": 0.0})
    for k, c in comp.items():
        for g, n in c["grp"].items():
            m = bym[g]; m["n"] += n; m["comp"].add(k); m["amt"] += float(amt.get((k, g), 0))
    mins = sorted([{"ministry": GROUP_NAME.get(g, g), "n": m["n"], "comp": len(m["comp"]), "amt": m["amt"] / 1e8} for g, m in bym.items()], key=lambda x: -x["amt"])
    fy_max = int(df["fy"].max())
    per = "%d〜%d年度" % (int(df["fy"].min()), fy_max)
    meth = ("内閣人事局が公表する「国家公務員法に基づく再就職状況の報告」（管理職職員が離職後2年以内に再就職した場合の届出）の再就職先と、"
            "調達ポータルの落札実績（%s）の落札者を、法人の種類（株式会社など）と表記ゆれを除いた名称で照合しました。"
            "出身府省は、届出の府省名または離職時の官職から判定し、出先機関（地方整備局など）は本府省にまとめています。"
            "『出身府省からの受注』は、その会社が、受け入れた元職員の出身府省（外局を含む）から落札した額の合計です。" % per)
    meth_en = ("Re-employment notices of senior national civil servants (Cabinet Bureau of Personnel Affairs) were matched by company name to "
               "national procurement awards (p-portal, %s). 'From the same ministry' = awards from the ministries the ex-officials came from." % per)
    src = [{"name": "国家公務員法に基づく国家公務員の再就職状況の報告", "org": "内閣官房内閣人事局", "url": INDEX, "license": "政府標準利用規約（第2.0版）"},
           {"name": "落札実績オープンデータ", "org": "調達ポータル（デジタル庁）", "url": pportal.PAGE, "license": "政府標準利用規約（第2.0版）"}]
    cols = [{"key": "company", "label": "会社・団体", "label_en": "Company"}, {"key": "same", "label": "出身府省からの受注（億円）", "label_en": "Awards from same ministry (100M JPY)", "type": "num", "fmt": "1", "bar": True},
            {"key": "n", "label": "受け入れた元職員", "label_en": "Ex-officials hired", "type": "num"}, {"key": "from", "label": "出身府省", "label_en": "From"},
            {"key": "share", "label": "受注全体に占める割合", "label_en": "Share of all awards", "type": "num", "fmt": "pct"}, {"key": "pos", "label": "主な地位", "label_en": "Main post"}]
    R = [{"id": "amount", "tab": "受注額", "tab_en": "Awards", "title": "元職員を受け入れた会社が、出身府省から受けた落札額", "title_en": "Awards from the ministry ex-officials came from",
          "desc": "落札額が多い順。個人の氏名は載せていません。", "rows": rows, "columns": cols, "method": meth, "method_en": meth_en,
          "share_label": "company", "share_value": "same", "trend": oc.trend(rows, "from", 50, "社", "社")},
         {"id": "people", "tab": "受け入れ人数", "tab_en": "Hires", "title": "国の幹部職員を多く受け入れた会社（落札実績のある会社）", "title_en": "Companies hiring the most ex-officials",
          "rows": sorted(rows, key=lambda x: (-x["n"], -x["same"])), "columns": cols, "method": meth, "method_en": meth_en, "share_label": "company", "share_value": "n"},
         {"id": "ministry", "tab": "府省別", "tab_en": "By ministry", "title": "府省別 元職員の再就職先への落札額", "title_en": "By ministry",
          "rows": mins, "method": meth, "method_en": meth_en, "share_label": "ministry", "share_value": "amt",
          "columns": [{"key": "ministry", "label": "出身府省", "label_en": "Ministry"}, {"key": "amt", "label": "再就職先への落札額（億円）", "label_en": "Awards (100M JPY)", "type": "num", "fmt": "1", "bar": True},
                      {"key": "comp", "label": "会社数", "label_en": "Companies", "type": "num"}, {"key": "n", "label": "再就職の件数", "label_en": "Re-employments", "type": "num"}]}]
    meta = {"data_period": per,
            "stats": [{"label": "照合できた再就職先の会社", "label_en": "Matched companies", "value": len(rows), "unit": "社"},
                      {"label": "その会社への出身府省からの落札額", "label_en": "Awards from same ministry", "value": sum(r["same"] for r in rows) / 1e4, "fmt": "1", "unit": "兆円"},
                      {"label": "読み込んだ再就職の届出", "label_en": "Notices read", "value": len(re_rows), "unit": "件"}],
            "sources": src}
    search = [{"n": r["company"], "s": r["from"], "k": [["出身府省からの受注", "%.1f億円" % r["same"]], ["受け入れ", "%d人" % r["n"]]]} for r in rows]
    oc.write(meta, R, search=search)


if __name__ == "__main__":
    oc.main(run)
