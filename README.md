# Rattle for Apple Silicon

[`rtmac`](rtmac) は Rattle のソースを Apple Silicon 用の Mach-O 実行ファイルに変換します。通常のビルドでは、ソースと機械語が同じ終了値を返すことを AnTT で証明し、証明書を実行ファイルに添えます。生成したプログラムは macOS 上で直接動き、Blink は不要です。

**証明の対象** は、外部入力や入出力のない、1 ファイルの `fn main() -> u8` です。整数演算、分岐、ループ、関数呼び出し、再帰を含む例があります。証明は受理した出力の終了値とモデル上の停止性を扱います。対応する言語機能と前提は [形式証明の詳細](proof/README.md) にまとめました。

## まず動作例を試すには？

Apple Silicon の Mac でリポジトリのルートから次のコマンドを実行します。同梱の実行ファイルは macOS 13 以降を対象にしています。

```sh
./examples/answer/answer
echo $?  # 42
./examples/abi/abi
echo $?  # 117
```

どちらも結果を終了コードで返します。[answer](examples/answer/src/main.rt) は 1 から 8 までの和に 6 を足します。[abi](examples/abi/src/main.rt) は 12 引数の関数、再帰、符号付き・符号なし整数の演算を検査します。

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

[セットアップ](tools/setup.sh) は [Rattle の固定リビジョン](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56) を取得し、証明を検査する AnTT を Mac 上でビルドします。依存物は `.toolchain/`、作業用のコピーは `.cache/` に置きます。

## ソースから証明付きでビルドするには？

次のコマンドは、各ソースから実行ファイルを生成して証明を検査します。`--check-exit` を指定すると、証明に合格したプログラムをさらに 2 回起動し、指定した終了値と照合します。

```sh
./rtmac build examples/answer/src/main.rt -o build/answer --check-exit 42
./rtmac build examples/abi/src/main.rt -o build/abi --check-exit 117
file build/answer build/abi
```

`build/` には実行ファイル、証明書（`.proof.antt`）、アセンブリ（`.s`）、検査記録（`.json`）が並びます。証明が成立しなければ、既存の出力を置き換えずに停止します。明示的に `--unproved` を指定した場合だけ、証明を省略して別の出力先にビルドできます。

## 証明を再検査するには？

`prove` は [一般定理](proof/Theorems.antt) を検査します。`verify` はソースと実行ファイルを読み直し、プログラムを起動せずに証明を再構成します。`--certificate` を指定すると、同梱の証明書との一致も確認します。

```sh
./rtmac prove
./rtmac verify examples/answer/src/main.rt examples/answer/answer \
  --certificate examples/answer/answer.proof.antt
./rtmac verify examples/abi/src/main.rt examples/abi/abi \
  --certificate examples/abi/abi.proof.antt
```

この移植は非公式です。[証明の読み方と試験手順](proof/README.md) に、標準ライブラリを使う方法、保証の範囲、検査記録の保存方法を記載しています。Rattle 由来のコードとライセンスは [NOTICE.md](NOTICE.md) を参照してください。
