from __future__ import annotations

import json
import re
from pathlib import Path

import json5

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "gkd.json5"
SRC = ROOT / "src"
APPS = SRC / "apps"


def ts_module(import_name: str, export_name: str, value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, indent=2)
    return (
        f"import {{ {import_name} }} from '@gkd-kit/define';\\n\\n"
        f"export default {import_name}({payload});\\n"
    )


def main() -> None:
    data = json5.loads(DIST.read_text(encoding="utf-8"))
    if data.get("id") != 957134:
        raise SystemExit(f"订阅 ID 不匹配，停止生成官方源码: {data.get('id')}")

    APPS.mkdir(parents=True, exist_ok=True)
    expected: set[str] = set()
    apps = data.get("apps") or []
    for app in apps:
        app_id = str(app.get("id") or "").strip()
        if not app_id or not re.fullmatch(r"[A-Za-z0-9_.-]+", app_id):
            raise SystemExit(f"非法 APP 包名，停止生成: {app_id!r}")
        filename = f"{app_id}.ts"
        expected.add(filename)
        (APPS / filename).write_text(
            ts_module("defineGkdApp", "default", app),
            encoding="utf-8",
        )

    for path in APPS.glob("*.ts"):
        if path.name not in expected:
            path.unlink()

    (SRC / "categories.ts").write_text(
        ts_module("defineGkdCategories", "default", data.get("categories") or []),
        encoding="utf-8",
    )
    (SRC / "globalGroups.ts").write_text(
        ts_module("defineGkdGlobalGroups", "default", data.get("globalGroups") or []),
        encoding="utf-8",
    )

    groups = sum(len(app.get("groups") or []) for app in apps)
    rules = sum(
        len(group.get("rules") or [])
        for app in apps
        for group in (app.get("groups") or [])
    )
    print(
        "官方源码生成完成: "
        f"apps={len(apps)}, groups={groups}, rules={rules}, "
        f"globalGroups={len(data.get('globalGroups') or [])}"
    )


if __name__ == "__main__":
    main()
