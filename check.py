"""答え合わせ。名簿を整えるプログラムが、人も日付も金額も失わずに動くかを調べる。

使い方:
    python3 check.py              ふだんの答え合わせ（数秒）
    python3 check.py --self-test  わざと間違いを入れた写しで、この答え合わせが見逃さないかを試す

合格なら最後の行が「合格」、1つでもだめなら「不合格」で、終了コードは1。
必要なもの: Python 3.11以降と pandas、pytest。使うデータはすべて架空。
"""
import hashlib
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from src.data_cleaning import HRDataCleaner  # noqa: E402

RAW = HERE / "data/raw/raw_hr_data.csv"
RAW_SHA256 = "d2599f9474835e5b97959253df27f9c60d2619fd41c4e4b69ed8bf99111a2632"
# 書き方がばらばらの架空の名簿。5人が8行に入っている
MESSY = pd.DataFrame(
    [
        ("EMP-1", "営業部", 300000, "2021-04-01"),
        ("ＥＭＰ－１", "営業部", 300000, "2021/4/1"),  # 1行目と同じ人（全角）
        ("EMP-2", "人事部", 280000, "2022/10/1"),
        (" EMP-2 ", "人事部", 280000, "2022-10-01"),  # 3行目と同じ人（前後に空白）
        ("EMP-3", None, 310000, "2020-01-15"),
        ("EMP-4", "開発部", 420000, "2019/7/1"),
        ("EMP-4", "開発部", 420000, "2019/7/1"),  # 6行目と同じ人
        ("EMP-5", "開発部", 390000, "2023-12-01"),
    ],
    columns=["employee_id", "department", "salary", "hire_date"],
).assign(status="Active", age=30)
MESSY_PEOPLE, MESSY_SALARY = 5, 300000 + 280000 + 310000 + 420000 + 390000

CONTACT = re.compile(r"[\w.+-]+@(?!(?i:example)\.)[\w-]+\.[\w.-]+|(?<![\d-])0\d{1,4}-\d{1,4}-\d{4}(?![\d-])|(?<![\d-])\d{4}[ -]\d{4}[ -]\d{4}(?![\d-])")
SECRET = re.compile(r"sk-[\w-]{20,}|AIza[\w-]{30,}|gh[pousr]_\w{30,}|AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY")


def same_id(v):
    return unicodedata.normalize("NFKC", str(v)).strip()


def compare(before, after):
    """整える前と後を比べ、失われたものを書き出す。"""
    people, out = set(before["employee_id"].map(same_id)), []
    if len(after) != len(people):
        out.append(f"人数: 正しくは {len(people)}人、結果は {len(after)}人")
    if gone := people - set(after["employee_id"].map(same_id)):
        out.append(f"消えた人が {len(gone)}人いる")
    for col in ("hire_date", "termination_date"):
        if col in before:
            first = before.assign(k=before["employee_id"].map(same_id)).drop_duplicates("k")
            a, b = int(first[col].notna().sum()), int(after[col].notna().sum())
            if b < a:
                out.append(f"{col}: {a}件のうち {a - b}件が、知らせもなく空欄になった")
    return out


def check_tests():
    """今あるテストが全部通る。"""
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=HERE, capture_output=True, text=True)
    return [] if run.returncode == 0 else [(run.stdout.strip().splitlines() or ["pytest が動かない"])[-1]]


def check_sample():
    """見本の名簿を整えても、人数・日付が合い、誰も消えない。"""
    raw = pd.read_csv(RAW)
    return compare(raw, HRDataCleaner(raw).clean_all())


def check_messy():
    """全角や空白の混じった番号は同じ人にまとめ、書き方の違う日付も読む。"""
    done = HRDataCleaner(MESSY).clean_all()
    out = compare(MESSY, done)
    if int(done["salary"].sum()) != MESSY_SALARY:
        out.append(f"月給の合計: 正しくは {MESSY_SALARY:,}円、結果は {int(done['salary'].sum()):,}円")
    return out


def check_raw():
    """受け取った元のデータ（data/raw）が、1文字も書き換わっていない。"""
    return [] if hashlib.sha256(RAW.read_bytes()).hexdigest() == RAW_SHA256 else ["data/raw/raw_hr_data.csv が元と違う"]


def check_public():
    """公開の場所なので、連絡先や合いかぎ（APIキー）が入っていない。"""
    out = []
    for p in sorted(HERE.rglob("*")):
        if not p.is_file() or {".git", "venv", ".venv", "node_modules"} & set(p.parts) or p.name in {"check.py", ".env"}:
            continue
        try:
            text = unicodedata.normalize("NFKC", p.read_text(encoding="utf-8"))
        except UnicodeDecodeError:
            continue
        # 見つけた値そのものは出さない（記録に残さないため）
        for name, pat in (("連絡先らしい値", CONTACT), ("合いかぎらしい値", SECRET)):
            if n := len(pat.findall(text)):
                out.append(f"{p.relative_to(HERE)} に{name}が {n}個ある")
    return out


CHECKS = [check_tests, check_sample, check_messy, check_raw, check_public]


def main():
    logging.disable(logging.CRITICAL)
    bad = 0
    for f in CHECKS:
        found = f()
        bad += bool(found)
        print(("NG  " if found else "OK  ") + f.__doc__.strip())
        for line in found[:5]:
            print("      - " + line)
    print(f"合格（{len(CHECKS)}項目）" if not bad else f"不合格（{len(CHECKS)}項目のうち {bad}項目）")
    return bad


def self_test():
    """わざと間違いを1つずつ入れて、ねらった項目がNGになるかを見る。"""
    clean = "src/data_cleaning.py"
    cases = [  # 何をするか, ファイル, 元の文字, 入れる間違い, NGになるはずの項目
        ("整えるときに、最後の1人を落とす", clean, "self.calculate_derived_fields()\n", "self.calculate_derived_fields()\n            self.df = self.df.iloc[:-1]\n", check_sample),
        ("番号をそろえずに重なりを消す", clean, ".str.normalize('NFKC').str.strip()", "", check_messy),
        ("書き方の違う日付を読まない", clean, ", format='mixed'", "", check_messy),
        ("元のデータの年齢を1つ直す", "data/raw/raw_hr_data.csv", ",150,", ",50,", check_raw),
        ("説明書に電話番号を書く", "README.md", "\n", "\n連絡先 090-0000-0000\n", check_public),
        ("離職率の計算を壊す", "src/kpi_calculator.py", "(terminated / total)", "(total / terminated)", check_tests),
    ]
    missed = 0
    for title, name, old, new, target in cases:
        with tempfile.TemporaryDirectory() as t:
            root = Path(t, "copy")
            shutil.copytree(HERE, root, ignore=shutil.ignore_patterns(".git", "venv", ".venv", "__pycache__"))
            text = (root / name).read_text(encoding="utf-8")
            assert old in text, f"{name} に「{old}」がない"
            (root / name).write_text(text.replace(old, new, 1), encoding="utf-8")
            run = subprocess.run([sys.executable, root / "check.py"], capture_output=True, text=True)
        ok = run.returncode == 1 and "NG  " + target.__doc__.strip() in run.stdout
        missed += not ok
        print(("OK  見つけた: " if ok else "NG  見逃した: ") + title)
    print(f"答え合わせの試験: {len(cases)}個の間違いのうち {len(cases) - missed}個を見つけた")
    return missed


if __name__ == "__main__":
    sys.exit(bool(self_test() if "--self-test" in sys.argv else main()))
