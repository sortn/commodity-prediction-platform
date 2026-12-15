import json
from pathlib import Path

import app


def main():
    if app.DB.exists():
        raise SystemExit('数据库已存在，已停止初始化以避免覆盖。')
    snapshot = Path(__file__).parent / 'data/workspace.snapshot.json'
    workspace = json.loads(snapshot.read_text(encoding='utf-8'))
    app.initialize()
    with app.connect() as database:
        database.execute('UPDATE workspace SET version=1, content=? WHERE id=1',
                         (json.dumps(workspace, ensure_ascii=False),))
    print(f'已初始化 {len(workspace["commodities"])} 个商品、{len(workspace["models"])} 个模型。')


if __name__ == '__main__':
    main()
