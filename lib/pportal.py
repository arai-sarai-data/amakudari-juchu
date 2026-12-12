"""調達ポータル「落札実績オープンデータ」（全件・年度別ZIP）の読み込み。
列（ヘッダなし）：調達案件番号, 調達案件名称, 落札決定日, 落札価格, 府省コード, 入札方式コード, 商号又は名称, 法人番号"""
import datetime as dt
import io
import json
import os
import re
import unicodedata
from pathlib import Path

import pandas as pd

from lib import oc

URL = "https://api.p-portal.go.jp/pps-web-biz/UAB03/OAB0301?fileversion=v001&filename=successful_bid_record_info_all_%d.zip"
PAGE = "https://www.p-portal.go.jp/pps-web-biz/UAB02/OAB0201"
CODES = json.loads((Path(__file__).with_name("pportal_codes.json")).read_text(encoding="utf-8"))
COLS = ["no", "title", "date", "price", "min", "method", "company", "corp"]


def load(years=8):
    fy_now = dt.date.today().year - (1 if dt.date.today().month < 4 else 0)
    frames = []
    local = os.environ.get("PPORTAL_DIR")    # 試験用：展開済みCSVのフォルダ
    for y in range(fy_now - years + 1, fy_now + 1):
        if local:
            p = Path(local) / ("successful_bid_record_info_all_%d.csv" % y)
            if not p.exists():
                continue
            b = p.read_bytes()
        else:
            z = oc.get(URL % y, cache=None if y >= fy_now - 1 else "pp_%d.zip" % y)
            files = oc.unzip(z)
            b = next((v for k, v in files.items() if k.lower().endswith(".csv")), None)
            oc.check(b is not None, "ZIPにCSVがありません: %d" % y)
        df = pd.read_csv(io.BytesIO(b), header=None, names=COLS, dtype=str, encoding="utf-8-sig", keep_default_na=False)
        frames.append(df)
        oc.log("p-portal", y, len(df))
    oc.check(frames, "落札実績を取得できませんでした")
    df = pd.concat(frames, ignore_index=True)
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["price", "date"])
    df = df[df["price"] > 0]
    df["fy"] = df["date"].dt.year - (df["date"].dt.month < 4)
    df["ministry"] = df["min"].map(CODES["ministries"]).fillna(df["min"])
    df["method_name"] = df["method"].map(CODES["methods"]).fillna(df["method"])
    df["zuii"] = df["method_name"].str.startswith("随意契約")
    df["key"] = [corp if corp else "N:" + norm_company(c) for corp, c in zip(df["corp"], df["company"])]
    oc.check(len(df) > 50000, "落札実績の件数が少なすぎます(%d)" % len(df))
    oc.check(df["ministry"].isin(CODES["ministries"].values()).mean() > 0.95, "府省コードの対応が取れません")
    return df


CORP_WORDS = ["株式会社", "有限会社", "合同会社", "合資会社", "合名会社", "一般社団法人", "一般財団法人", "公益社団法人", "公益財団法人",
              "独立行政法人", "国立研究開発法人", "国立大学法人", "学校法人", "社会福祉法人", "特定非営利活動法人", "医療法人",
              "(株)", "(有)", "(一社)", "(一財)", "(公社)", "(公財)", "(独)", "(国研)"]


def norm_company(s):
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r"\s", "", s)
    for w in CORP_WORDS:
        s = s.replace(w, "")
    s = re.sub(r"[・･\.,，、]", "", s)
    return s.upper()


YEARISH = re.compile(r"(令和|平成)(元|\d+)年度?|R\d+年度?|20\d\d年度?|\d+年度|第\d+期|\d+月分?|\(\d+\)|（\d+）")


def norm_title(s):
    s = unicodedata.normalize("NFKC", str(s))
    s = YEARISH.sub("", s)
    s = re.sub(r"[\s　]", "", s)
    return s
