# Rattle for Apple Silicon

[`rtmac`](rtmac) は Rattle の `.rt` ファイルから、Apple Silicon 用の Mach-O 実行ファイルを生成する実験版コンパイラです。生成したプログラムは macOS 上で直接動きます。Blink は不要です。

**対応範囲**　整数、分岐、ループ、関数呼び出し、再帰などを扱います。浮動小数点演算や可変の静的データには未対応です。arm64 向けコード生成の正しさは形式証明されていないため、ビルド時に `--unproved` を指定します。

## まず動作例を試すには？

Apple Silicon の Mac でリポジトリのルートから次のコマンドを実行します。同梱の実行ファイルは macOS 13 以降を対象にしています。

```sh
./examples/answer/answer
echo $?  # 42
./examples/abi/abi
echo $?  # 117
```

どちらも結果を終了コードで返します。[answer](examples/answer/src/main.rt) は 1 から 8 までの和に 6 を足します。[abi](examples/abi/src/main.rt) は 12 個の引数を渡す関数、再帰、符号付き・符号なし整数の演算を検査します。

## コンパイラを準備するには？

ビルドには macOS SDK と Clang を含む Apple の開発ツール、Git、arm64 版 Python 3.9 以降、GNU ツール、Rust が必要です。以下は `micromamba` と `rustup` を使う場合の初回手順です。

```sh
mkdir -p .toolchain
micromamba create --no-rc -y -p "$PWD/.toolchain/gnu" --override-channels -c conda-forge \
  bash coreutils findutils grep sed gawk diffutils
rustup toolchain install nightly-2026-08-15 --profile minimal
./tools/setup.sh
./rtmac doctor
```

[セットアップ](tools/setup.sh) は [Rattle の固定リビジョン](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56) を取得し、コンパイル時に使う AnTT を Mac 上でビルドします。依存物は `.toolchain/`、作業用のコピーは `.cache/` に置きます。

## ソースから作り直すには？

次のコマンドで生成した実行ファイルを各 2 回起動し、終了コードを確認します。`--freestanding` は組み込みの基本型を使う例に向けて、空の `core` を選びます。

```sh
./rtmac build --unproved --freestanding examples/answer/src/main.rt -o build/answer --check-exit 42
./rtmac build --unproved --freestanding examples/abi/src/main.rt -o build/abi --check-exit 117
file build/answer build/abi
```

`build/` には実行ファイル、生成したアセンブリ（`.s`）、入力と実行結果の記録（`.json`）が並びます。コンパイラの回帰試験は `python3 tests/test_native.py`、整数演算の比較試験は `python3 tests/scalars.py` で実行できます。

## コード生成はどこで行う？

[参照コンパイラのフロントエンド](compiler/frontend.py) が中間表現を作ります。[Mach.antt](antt/Mach.antt) と [ir.py](compiler/ir.py) が必要な関数とデータを取り出し、[arm64.py](compiler/arm64.py) が AArch64 命令を生成します。[emit.py](compiler/emit.py) は Apple のツールでアセンブルとリンクを実行し、CPU の種類、署名、依存ライブラリを確認します。

この移植は非公式です。Rattle 由来のコード、変更箇所、ライセンスは [NOTICE.md](NOTICE.md) に記載しています。
