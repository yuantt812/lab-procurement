"""Populate an existing MySQL schema using a separately configured seed account."""

from . import ledger, runtime

if __name__ == "__main__":
    ledger.init_db(runtime.DATA, mysql=True)
    print("已导入教学用例 " + "、".join(ledger.CASES) + "。")
