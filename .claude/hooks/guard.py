#!/usr/bin/env python3
"""消す操作と、このフォルダの外への操作を、始まる前に止める。

Claude Code の PreToolUse フック。動くのは、Mac での会話と、リポジトリが1つのふつうの
クラウド会話。Projects のクラウドスレッドでは動かない（公式の仕様）。
よくある書き方を止める柵で、すべての抜け道をふさぐものではない。

試す: python3 .claude/hooks/guard.py --self-test
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

START = r"(?:^|[;&|(`\n]|\$\(|\b(?:sudo|xargs|then|do|else|env|command|exec)\s+(?:-\S+\s+)*)\s*"
DELETE = re.compile(
    START + r"(?:\S*/)?(?:rm|rmdir|unlink|shred|trash)\b"
    r"|\bfind\b[^\n;|]*\s-(?:delete|exec(?:dir)?\s+(?:\S*/)?rm)\b"
    r"|\bgit\s+(?:-\S+\s+(?:\S+\s+)?)*rm\b"
    r"|\b(?:os\.(?:remove|unlink|rmdir|removedirs)|shutil\.rmtree|\.unlink|fs\.(?:rm|unlink|rmdir)\w*)\s*\("
)
DISCARD = re.compile(
    r"\bgit\s+(?:-\S+\s+(?:\S+\s+)?)*(?:"
    r"clean\b|reset\s+[^\n;|&]*--hard|restore\b(?![^\n;|&]*--staged)|checkout\s+(?:[^\n;|&]*\s)?(?:--|\.)(?:\s|$)"
    r"|stash\s+(?:drop|clear)|branch\s+[^\n;|&]*-D\b"
    r"|push\b[^\n;|&]*(?:\s--force(?:-with-lease)?|\s-f\b|\s--delete|\s\+\S|\s:\S))"
)
HOME_PATH = re.compile(r"(?<![\w.])(?:~|\$HOME|\$\{HOME\}|/Users/[^/\s'\"]+|/home/[^/\s'\"]+)(?:/[^\s'\";|&<>()]*)?|(?<![\w./])\.\.(?:/[^\s'\";|&<>()]*)?")


def judge(data, project):
    """止めるなら (判定, 理由)、止めないなら None を返す。"""
    project = Path(project).resolve()
    home, cwd = Path.home(), Path(data.get("cwd") or project)
    allowed = [project, Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()]
    allowed += [home / ".claude" / d for d in ("projects", "skills", "plugins")]
    if data.get("scratchpad_dir"):
        allowed.append(Path(data["scratchpad_dir"]).resolve())

    def outside(raw):
        p = Path(os.path.expanduser(re.sub(r"^\$(?:HOME|\{HOME\})", "~", raw)))
        p = (p if p.is_absolute() else cwd / p).resolve()
        return not any(p == a or a in p.parents for a in allowed)

    given = data.get("tool_input") or {}
    if data.get("tool_name") == "Bash":
        cmd = given.get("command", "")
        if DELETE.search(cmd):
            return "deny", "ファイルを消す操作は、しない決まりです。消したいものの名前と理由を本人に伝え、消すのは本人に任せてください。"
        if DISCARD.search(cmd):
            return "ask", "元に戻せない Git の操作です。消えるものを確かめてから決めてください。"
        if bad := [m for m in HOME_PATH.findall(cmd) if outside(m)]:
            return "deny", f"このフォルダの外（{bad[0]}）には触らない決まりです。要るなら、場所と理由を本人に伝えてください。"
        return None
    path = given.get("file_path") or given.get("notebook_path") or given.get("path")
    if path and outside(path):
        return "deny", f"このフォルダの外（{path}）には触らない決まりです。要るなら、場所と理由を本人に伝えてください。"
    return None


def self_test():
    project = tempfile.mkdtemp(dir=Path.home())
    sh = lambda c: {"tool_name": "Bash", "tool_input": {"command": c}}
    f = lambda tool, p: {"tool_name": tool, "tool_input": {"file_path": p}}
    cases = [
        ("deny", sh("rm -rf data")), ("deny", sh("ls && rm a.csv")), ("deny", sh("/bin/rm a.csv")), ("deny", sh("sudo rm a")),
        ("deny", sh("find . -name '*.csv' -delete")), ("deny", sh("ls | xargs rm")), ("deny", sh("git rm a.md")),
        ("deny", sh("python3 -c \"import os; os.remove('a')\"")), ("deny", sh("python3 -c \"import shutil; shutil.rmtree('d')\"")),
        ("deny", sh("cat ~/Documents/memo.txt")), ("deny", sh("cp a.csv $HOME/Desktop/")), ("deny", sh("cat ../other/a.md")),
        ("deny", f("Write", "~/Desktop/a.md")), ("deny", f("Edit", "../other/a.md")), ("deny", f("Read", str(Path.home() / ".ssh/id_rsa"))),
        ("ask", sh("git reset --hard HEAD~1")), ("ask", sh("git push --force origin main")), ("ask", sh("git clean -fd")), ("ask", sh("git checkout -- a.md")),
        (None, sh("python3 check.py --self-test")), (None, sh("git push -u origin claude/new")), (None, sh("git restore --staged a.md")),
        (None, sh("git checkout -b claude/form")), (None, sh("grep -rn 'rm ' docs")), (None, sh("echo alarm; ls firm")), (None, sh("git diff main...HEAD")),
        (None, f("Write", "docs/a.md")), (None, f("Read", project + "/check.py")), (None, f("Write", "/tmp/a.md")),
    ]
    wrong = 0
    for want, data in cases:
        got = judge({**data, "cwd": project}, project)
        ok = (got[0] if got else None) == want
        wrong += not ok
        what = data["tool_input"].get("command") or f"{data['tool_name']} {data['tool_input']['file_path']}"
        print(("OK  " if ok else "NG  ") + {"deny": "止める", "ask": "聞く", None: "通す"}[want] + ": " + what.replace(str(Path.home()), "~"))
    os.rmdir(project)
    print(f"柵の試験: {len(cases)}件のうち {len(cases) - wrong}件が決まりどおり")
    return wrong


def main():
    try:
        data = json.load(sys.stdin)
        found = judge(data, os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".")
    except Exception as e:  # 読めないときは通さない
        print(f"柵が入力を読めないので止めました: {type(e).__name__}", file=sys.stderr)
        return 2
    if found:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": found[0], "permissionDecisionReason": found[1]}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(bool(self_test()) if "--self-test" in sys.argv else main())
