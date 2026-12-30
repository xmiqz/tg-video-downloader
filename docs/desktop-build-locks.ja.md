# デスクトップビルドと CI の依存関係ロック

CI と Linux、macOS の CLI ビルド、および以下の依存関係の解決例では CPython 3.12 を使用します。Windows のリリースビルドは CPython 3.14.11 に固定し、パッケージ作成前にアーキテクチャと実際の OpenSSL バージョンを確認します。ロックは環境ごとに分けます。

- Windows の GUI・TUI（x64／ARM64）：`requirements/desktop-windows.txt`。サーバーの依存関係を再利用し、PyInstaller を追加します。
- Linux・macOS の CLI（各 x64／ARM64）：`requirements/desktop-cli.txt`。
- リポジトリのテスト（Ubuntu／Windows x64）：`requirements/dev.txt` から `requirements/ci-lock.txt` を生成します。

対応するロックファイルは uv 0.13.9 で再生成してください。以下は Windows ビルドの例です。他のロックファイルでは、入力・出力のファイル名を対応するものに置き換えます。

```bash
uv pip compile requirements/desktop-windows.txt --python-version 3.12 \
  --universal --default-index https://pypi.org/simple \
  --generate-hashes --no-header --no-annotate -o requirements/desktop-windows-lock.txt
```

ファイル先頭の説明は残してください。依存関係の解決では、制約を満たす既存のロック済みバージョンが優先されます。意図的に更新する場合に限り `--upgrade-package PACKAGE` を指定します。Windows と macOS の環境マーカーを確認し、PR で全 6 ターゲットのパッケージをビルドして、Windows の QR コードログインも確認してください。ハッシュ検証を省略してロックを回避しないでください。ビルドツールのロックは、pip と setuptools の汎用 wheel を固定します。setuptools は PyInstaller に必要で、ソース配布物からのビルドを唯一許可している `pyaes` にも使われます。

ロックファイルはビルド対象のコミットに含まれるものを使用します。古いコミットにロックファイルがなければ処理を停止し、ロックなしのインストールには切り替えません。Python の依存関係を固定しても、ランナー全体、署名ツール、出力のタイムスタンプまでは固定されず、成果物のバイト単位の一致は保証されません。

対応する依存関係をインストールした環境で、リポジトリのルートから実行します。ソース実行時は従来どおりルートの既存データを使用します。

- Windows 画面 · `python src/gui.py`
- ターミナル · `python src/tg_video_dl.py`
- サーバーの引数 · `python src/server_app.py --help`
- デスクトップのビルド · `python build/desktop.py dist`
