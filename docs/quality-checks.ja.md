# TVD 品質チェック

- **Ruff** は明らかな構文エラーと未定義の名前を検出します。コードの整形は行いません。
- **mypy** はデータモデル、整合性検証、ダウンロードエラー、I/O、ストレージ、再試行の 6 つの主要モジュールを型チェックします。サードパーティーライブラリで型情報が不足している箇所や、対象外のモジュールは確認済みとは見なしません。

同一コミットの Windows と Linux の独立環境で Python 3.12、Node 22、依存関係、カバレッジを検証します。両環境で `tools/coverage_gate.py` が定めるバックエンドの文 80% とコアの分岐 90% を満たす必要があります。OS 固有のスキップ項目はもう一方の環境で確認します。

公開 CI では[署名付き結果](repository-sync.md)を検証し、コンパイル、静的解析、依存関係の検査を実行します。Linux x64 の品質ツール用ロックは次のコマンドで更新します。

```bash
uv pip compile requirements-quality.txt --python-version 3.12 \
  --python-platform x86_64-manylinux_2_28 --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -c requirements-ci-lock.txt -o requirements-quality-lock.txt
```
