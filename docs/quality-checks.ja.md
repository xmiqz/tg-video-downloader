# TVD 3.0 の Python 品質チェック

- **Ruff** は明らかな構文エラーと未定義の名前を検出します。コードの整形は行いません。
- **mypy** はデータモデル、整合性検証、ダウンロードエラー、I/O、ストレージ、再試行の 6 つの主要モジュールを型チェックします。サードパーティーライブラリで型情報が不足している箇所や、対象外のモジュールは確認済みとは見なしません。
- **カバレッジ**：CI の実行サマリーには、バックエンドの文カバレッジと主要モジュールの分岐カバレッジが表示されます。目標はそれぞれ **80% と 90%** です。通常の PR では不足を報告しますが、既存の不足を理由にテストを改善する PR を阻止しません。`python-quality` を手動実行するときに `enforce_release_coverage` を有効にすると、どちらか一方でも未達の場合に失敗します。通常のワークフローが成功しても、この確認の代わりにはなりません。

集計するファイルの範囲は `tools/coverage_gate.py` が定義します。実行されずレポートに現れない対象ファイルも集計します。ローカルで確認するには次を実行します。

```bash
python -m coverage run --branch --source=. -m pytest -q
python -m coverage json -o coverage.json
python -m tools.coverage_gate coverage.json --enforce
```

品質チェック用ツールの依存関係を更新するときは、CPython 3.12／Linux x64 向けに uv で解決し、CI の共通ロックとの互換性を保ちます。

```bash
uv pip compile requirements-quality.txt --python-version 3.12 \
  --python-platform x86_64-manylinux_2_28 --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -c requirements-ci-lock.txt -o requirements-quality-lock.txt
```
