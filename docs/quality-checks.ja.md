# TVD 3.1 の Python 品質チェック

- **Ruff** は明らかな構文エラーと未定義の名前を検出します。コードの整形は行いません。
- **mypy** はデータモデル、整合性検証、ダウンロードエラー、I/O、ストレージ、再試行の 6 つの主要モジュールを型チェックします。サードパーティーライブラリで型情報が不足している箇所や、対象外のモジュールは確認済みとは見なしません。
- **カバレッジ**：CI はバックエンドの文カバレッジと主要モジュールの分岐カバレッジを確認します。目標は従来どおり **80% と 90%** です。通常の PR は不足を報告し、`release/<version>` から `main` への PR では主要モジュールの分岐カバレッジ 90% を自動的に必須とし、バックエンドのカバレッジも報告します。`python-quality` を手動で実行する際に `enforce_release_coverage` を有効にすると、いずれかの目標に達しない場合に失敗します。通常のワークフローの成功はリリース全体の受け入れ確認の代わりにはなりません。
- **依存関係のセキュリティ**：CI とデスクトップ・コンテナの正式リリースでは、正確なソースコミットに対して `tools/dependency_security_gate.py` を実行します。有効な例外がなければ、高・重大・深刻度不明の脆弱性はリリースを阻止します。例外は該当する依存関係、バージョン、アドバイザリと一致し、有効期限内でなければなりません。チェックのエラーやセキュリティ結果の欠落を合格とは見なしません。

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
