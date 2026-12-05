# コンテナビルドの依存関係ロック

このロックファイルは開発・CI 用のコンテナビルドに使います。デスクトップ向けパッケージの作成や、ローカルでの Python インストールには影響しません。

- `Dockerfile` の 2 つのステージは、公式 Python 3.12 Slim の同じマルチアーキテクチャインデックスのダイジェストを参照します。更新時は `linux/amd64` と `linux/arm64` の両方が含まれることを確認し、特定アーキテクチャの子ダイジェストを誤って指定しないでください。
- `requirements-server.txt` は直接依存関係と対応バージョンの範囲を定義します。コンテナは `requirements-server-lock.txt` に記載された固定バージョンの実行時依存関係だけを、SHA-256 を検証してインストールします。ロックファイルには配布物のハッシュが記録され、ビルド時には対象アーキテクチャの wheel のみ許可されます。ソースからのビルドを許可するのは `pyaes` だけです。
- `requirements-server-build-lock.txt` は pip と、`pyaes` のビルドに使用する setuptools の汎用 wheel を固定します。未固定のビルド依存関係を取得しないよう、ビルド分離を無効にしています。ビルド後に setuptools を削除し、`pip check` を実行します。

直接依存関係の変更や計画的なセキュリティ更新では、**uv 0.13.9 と Python 3.12** を使い、両アーキテクチャ向けに PyPI から依存関係を解決して、結果を比較します。

```bash
tmp=$(mktemp -d)
for arch in x86_64 aarch64; do
  cp requirements-server-lock.txt "$tmp/$arch.txt"
  uv pip compile requirements-server.txt --python-version 3.12 \
    --python-platform "$arch-manylinux_2_28" --default-index https://pypi.org/simple \
    --generate-hashes --no-header -o "$tmp/$arch.txt"
done
diff -u "$tmp/x86_64.txt" "$tmp/aarch64.txt"
```

既存のロック済みバージョンは制約を満たす限り優先されます。特定の依存関係を更新する場合は、両方に同じ `--upgrade-package PACKAGE` を指定します。結果が一致したら冒頭の説明を残し、実行時ロックの依存関係の項目を置き換えます。一致しなければ、適切な環境マーカーを付けるか、アーキテクチャごとにロックを分けてください。ビルドツールの更新時は、対応する PyPI リリースで汎用 wheel の SHA-256 を確認します。マージ前に PR のワークフローで両アーキテクチャのイメージを再ビルドし、起動を確認してください。

これらを固定することでバージョンのずれを抑え、ハッシュが一致しないファイルを拒否できます。ただし、イメージのバイト単位の再現性を保証するものではありません。
