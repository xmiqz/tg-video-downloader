# デスクトップビルドと CI の依存関係ロック

3.1 の正式な Windows GUI・TUI ビルドは CPython 3.14.11 を使用し、OpenSSL 3.5.10 以降を必要とします。Linux・macOS の CLI ビルドとリポジトリの CI テストでは CPython 3.12 を使用します。既存の Windows 汎用ロックの依存関係解決基準は CPython 3.12 のままであり、実際の Windows ビルドではロックに従って依存関係を検証してインストールします。ロックファイルを分け、不要な環境にテストツールや GUI の依存関係を持ち込まないようにしています。

- Windows の GUI・TUI（x64／ARM64）：`requirements-desktop-windows.txt`。サーバーの依存関係を再利用し、PyInstaller を追加します。
- Linux・macOS の CLI（各 x64／ARM64）：`requirements-desktop-cli.txt`。
- リポジトリのテスト（Ubuntu／Windows x64）：`requirements-dev.txt` から `requirements-ci-lock.txt` を生成します。

対応するロックファイルは uv 0.13.9 で再生成してください。以下は既存の Windows ロックの Python 3.12 解決基準を再現する例であり、パッケージのビルド時に使う Python のバージョンとは異なります。他のロックファイルでは対応する入出力ファイル名を使用します。

```bash
uv pip compile requirements-desktop-windows.txt --python-version 3.12 \
  --universal --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -o requirements-desktop-windows-lock.txt
```

ファイル先頭の説明は残してください。依存関係の解決では、制約を満たす既存のロック済みバージョンが優先されます。意図的に更新する場合に限り `--upgrade-package PACKAGE` を指定します。Windows と macOS の環境マーカーを確認し、PR で全 6 ターゲットのパッケージをビルドして、Windows の QR コードログインも確認してください。ハッシュ検証を省略してロックを回避しないでください。ビルドツールのロックは、pip と setuptools の汎用 wheel を固定します。setuptools は PyInstaller に必要で、ソース配布物からのビルドを唯一許可している `pyaes` にも使われます。

ロックファイルはビルド対象のコミットに含まれるものを使用します。古いコミットにロックファイルがなければ処理を停止し、ロックなしのインストールには切り替えません。Python の依存関係を固定しても、ランナー全体、署名ツール、出力のタイムスタンプまでは固定されず、成果物のバイト単位の一致は保証されません。
