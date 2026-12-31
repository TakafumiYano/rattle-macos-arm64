# Apple Silicon 版の形式証明

[`rtmac`](../rtmac) は、生成したファイルごとに翻訳の正しさを検証します。検査対象は、1 本の `.rt` ファイルから得たバイト列と、リンクと署名を終えた Mach-O ファイルの全バイトです。検査には Rattle と同じ証明支援系 AnTT を使います。

**観測する結果** は `fn main() -> u8` が返す 0 から 255 までの値です。対象は引数や外部入力がなく、入出力を伴わずに終了するプログラムです。たとえば [answer](../examples/answer/src/main.rt) の [証明書](../examples/answer/answer.proof.antt) を開くと、末尾に `published : Published bare input octets 42` という命題があります。`input` はソース、`octets` は実行ファイル、`42` は両者に共通する終了値です。

## どんな場合に正しいと言えるか？

[`source_to_image`](Reference.antt) は、任意の入力、ステップ上限、コード生成器について、検証付きコンパイラがファイルを返した場合に `Preserves` が成立することを証明します。`producer` は実行ファイルの候補を返す関数です。証明書では候補を定数として渡し、そのバイト列が条件を満たすかをカーネルで計算します。

```text
compile_bytes input mir_fuel arm_fuel producer ≡ some image
    → Preserves input image
```

この結論には次の二つの意味があります。① Rattle の参照実装から作った中間表現（MIR）に、値 `n` を返す、外部イベントのない実行が少なくとも一つ存在します。② 読み込んだファイルに対する A64 モデルのすべての実行が、有限ステップで同じ `n` を返します。異常停止、別の終了値、無限実行は除外されます。ソース側の存在証明には上流の [`MayEnd`](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/logic/semantics/machine/src/Machine.antt) を使います。

| 証明の段階 | 検証する内容 |
| --- | --- |
| [Reference](Reference.antt) | `aarch64-macos` の先頭行と末尾の改行を確認し、参照実装で構文解析、名前解決、MIR 生成を再計算する。アプリ側に失敗や除外項目があれば拒否する。 |
| [Mir](Mir.antt)・[Stable](Stable.antt) | 実行の各ステップを Rattle の遷移関係で正当化する。同じ初期状態とスケジュールから得た成功結果は、ステップ上限によらず一致する。 |
| [Image](Image.antt)・[Bytes](Bytes.antt) | エントリー位置と実行範囲を検査する。取り出した命令が整列済みの 4 バイトをリトルエンディアンで読んだ値と一致する。 |
| [Machine](Machine.antt)・[Execution](Execution.antt) | 対象命令をデコードする。終了に到達する証拠から、全実行の停止性、異常停止の排除、結果の一意性を導く。 |
| [Refinement](Refinement.antt)・[Compiler](Compiler.antt) | Rattle の実行とネイティブ実行を同じ終了値で結ぶ。検証が拒否した出力は、コンパイル成功に含めない。 |
| [Observation](Observation.antt)・[Independence](Independence.antt) | 証明書に書かれた具体的な値を両側で保証する。同じソースとライブラリから受理した二つのファイルでは、生成方法や上限が違っても終了値が一致する。 |
| [File](File.antt)・[Replay](Replay.antt) | 実行中の各命令がファイル内の整列した 4 バイトから読めることと、そのバイト列をデコードすれば次の状態が得られることを証明する。 |
| [Publication](Publication.antt) | `source_to_file` は、受理した出力をバイト列で表すと、終了値 `n` が存在し、`Published lib input octets n` が成り立つことを示す。 |

## 命令ごとにどこまで証明したか？

[整数演算](Operators.antt) と [単項演算](Unary.antt) の定理は、指定の命令が該当アドレスに置かれているという前提で、任意の 64 ビット入力に適用できます。比較対象は上流の [RattleMini の演算定義](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/bootstrap/proof/src/Machine/Meaning.antt) です。

| 対象 | 定理の範囲 |
| --- | --- |
| 二項演算 15 種 | 加減算、乗算の下位・上位、符号なし除算と剰余、論理演算、シフト、比較。除算と剰余は除数が正の場合に成立する。0 の場合は停止命令に到達する。 |
| 単項演算 11 通り | 8・16・32・64 ビットからのゼロ拡張と符号拡張、先頭と末尾のゼロ数、1 のビット数。[Counting](Counting.antt) では、ビット反転と SIMD の集計も証明する。 |
| [Bank](Bank.antt)・[Storage](Storage.antt) | レジスタとスタックに使う木構造の更新で、指定した位置だけが変わる。バイト単位で初期化状態を記録し、未初期化部分の読み出しを拒否する。 |
| [Frame](Frame.antt)・[Access](Access.antt) | 整列、容量などの条件を満たすとき、関数の入口でフレームポインタと戻り先を退避する。退避領域が保たれていれば、復帰時に呼び出し元の状態を回復する。 |
| [Control](Control.antt) | 分岐先が命令の範囲に収まるとき、`B`、`BL`、`CBNZ`、`B.cond` が前方・後方の正しい番地へ移る。条件分岐では指定した条件が成り立つときにだけ移る。`BL` は次の命令の番地を復帰先に保存する。 |
| [Arguments](Arguments.antt) | 内部呼び出しで 9 番目以降の引数を渡すとき、送信側の `STR` と受信側の `LDR` が同じ 8 バイトを参照する。引数の領域は局所変数と重ならず、読み出す値は書き込んだ値に等しい。 |

実際にビルドする際は [参照フロントエンド](../compiler/frontend.py)、[Mach.antt](../antt/Mach.antt)、[IR の読み出し](../compiler/ir.py)、[命令生成](../compiler/arm64.py)、[Apple のアセンブラとリンカ](../compiler/emit.py) を順に使います。各出力の保証はリンク後の命令を直接検査して得ます。演算の一般定理で使う 26 通りの命令列と、実際の生成器を通した例の命令列・次の命令位置との対応も [試験](../tests/test_isa.py) で検査します。

引数の証明では、先頭 8 個をレジスタで渡し、残りをスタックに置く内部規約を扱います。仮定は 16 バイト整列、十分な空き容量、1,024 個以下の引数、受け渡しの間に対象の引数が上書きされないことです。[上限の試験](../tests/test_arguments.py) は 1,024 引数の関数を生成し、リンク後の 1,016 組の命令を照合します。最後の引数の値 `173` を実機とモデルで確認します。

## どうやって検査を再現するか？

[セットアップ](../README.md) を終えたら、リポジトリのルートで次を実行します。`--work` には新しいディレクトリ名を指定します。`prove` と `verify` は対象プログラムを起動しません。

```sh
./rtmac prove --work build/theory
./rtmac verify examples/answer/src/main.rt examples/answer/answer \
  --certificate examples/answer/answer.proof.antt --work build/replay
(
  checker="$PWD/.toolchain/antt"
  cd build/replay/proof
  "$checker" check --no-cache --step-limit 400000000000 \
    --memory-limit 24GiB src/Certificate.antt
)
```

検査記録は `build/replay/proof/audit.json`、検査した命題は `build/replay/proof/src/Certificate.antt` に残ります。最後のコマンドは、保存した命題を AnTT で直接検査します。手元のソースとバイナリが現在もその証明書に対応するかを確認するときは、改めて `verify` を使います。

| 証明書の宣言 | 読み方 |
| --- | --- |
| `input`・`image`・`octets` | ソースの全バイト、命令を効率よく参照するためのファイル表現、ファイルを先頭から順に並べたバイト列。 |
| `exact` | ファイル表現を 1 バイトずつ読み直した結果が `octets` と一致する。 |
| `accepted`・`correct` | 参照翻訳と両側の実行が検査に合格し、一般定理の結論を適用できる。 |
| `exit_status`・`agreement` | 実行ファイルが返す具体的な値と、その値に対応する Rattle の実行証拠。 |
| `published` | 入力と出力の両方をバイト列で指定した命題。`replay` は、どの実行のどの時点でも、実行中であれば該当する 4 バイトから次の状態を再現できることを示す。 |

既定の上限は MIR が 100,000 ステップ、A64 が 1,000,000 命令です。上限に達しても結果が出なければ拒否します。`--mir-steps` と `--arm-steps` で変更できます。保存した証明書と照合するときは、ビルド時と同じ値を指定します。証明書の冒頭に、証明と参照実装をそれぞれ識別する SHA-256 を記録します。証明の版が異なる場合も一致検査で拒否します。`--unproved` は検査を省く互換用の明示指定で、証明書は生成しません。

## 標準ライブラリを使う場合は？

通常の `build` と `verify` は `--freestanding` です。最小の `core` もソースから再計算します。`--with-core` を指定すると、上流の標準ライブラリを準備し、固定した名前表と中間表現を使ってアプリのソースを再検査します。この場合の命題は `PreservesIn pinned input image` です。

```sh
./rtmac build --with-core tests/core.rt -o build/wrapped \
  --work build/library --check-exit 42
./rtmac verify --core-from build/library tests/core.rt build/wrapped \
  --certificate build/wrapped.proof.antt
```

この例では `250u8.wrapping_add(48)` が 42 を返します。`verify --core-from` は、保存したライブラリの内容を固定値と照合してから取り込みます。アプリの中間表現や以前の検査結果は取り込みません。固定した上流版では `core` 内に 101 件の除外項目があります。ビルド時にその一覧を照合し、アプリ側では 1 件の除外も認めません。

標準ライブラリの由来も検査するには、次のコマンドを実行します。[検査式の生成器](../compiler/library.py) が固定版の `.rt` ファイル 394 本を読み込み、保存した各段階の値が参照実装の計算結果と一致することを AnTT で証明します。ライブラリを使う個々のビルドでは、この追加検査を省き、名前表と MIR の内容をハッシュ値で照合します。

```sh
./rtmac prove --core-from build/library --work build/core-check
```

| 検査する等式 | 件数 |
| --- | ---: |
| ファイルの構文解析 | 60 |
| 宣言の読み込み | 23 |
| インポート解決 | 1 |
| 名前表の確定 | 1 |
| 18,059 項目を連続する区間に分けた MIR への変換 | 175 |
| **合計** | **260** |

検査の集計は `build/core-check/core/summary.json` に、個別の等式は `build/core-check/core/src/Check*.antt` に残ります。各等式は、その段階の計算結果と保存値との一致を示します。標準ライブラリ内の各関数が利用者の意図を満たすかどうかは扱いません。

## 何を前提にするか？

[検査器](../compiler/prove.py) は毎回 `antt report --no-cache` を使い、穴、未検査の仮定、キャッシュからの採用、不完全な依存関係があれば失敗します。AnTT の出力で `admitted` はカーネルが受理した宣言を表します。`kernel_checked` と `assumed` も確認します。検査に使った外部モジュールの名前と内容を固定版のハッシュ値と照合します。カーネルのネイティブ拡張 `nat`、`char`、`string` を使うため、監査結果の `trust.clean` は `false` です。

**信頼する部分** は AnTT カーネルと上記の拡張、参照翻訳と実行意味論、ファイルの読み出しと証明入力への変換、ここで記述した Mach-O・A64 モデルと実機の対応です。OS が署名を検査して所定のコードを変更せずに読み込み、16 バイト整列の SP と、実行に必要なスタックを与えると仮定します。モデルは最大 1 MiB のスタックと、呼び出し元のフレームポインタ・戻り先を表す記号を使います。割り込み、外部からのメモリ変更、ハードウェア障害は扱いません。

Python の全実装、Apple のリンカ、macOS、実 CPU 自体の正しさはこの定理の対象外です。参照フロントエンドをソースの意味の定義として使います。任意の入力がコンパイルに成功すること、すべてのソース実行の一意性、利用者の `requires`・`ensures`・`#[total]` の一般的な妥当性は保証しません。浮動小数点、可変の静的データ、外部呼び出し、スレッド、システムコールを必要とするプログラムは対象外です。

モデルの照合には [Apple の arm64 呼び出し規約](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms)、[Mach-O ヘッダー](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/loader.h)、[Arm の A64 命令仕様](https://developer.arm.com/documentation/ddi0602/latest/)、[AAPCS64](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst) を参照しています。

## 回帰試験には何が含まれるか？

次の試験では、正常な例、署名し直した異なる命令列、無限ループ、未初期化の読み出し、ステップ上限の不足などを確認します。監査記録の書き換え、参照実装の変更、必要な証明の欠落も拒否されるか試します。`test_core.py` は標準ライブラリを含めて作り直し、原本から 260 件の等式も検査するため、他の試験より時間がかかります。

```sh
python3 -B tests/test_native.py
python3 -B tests/test_proof.py
python3 -B tests/test_isa.py
python3 -B tests/test_arguments.py
python3 -B tests/scalars.py
python3 -B tests/test_core.py
```

実機での演算比較や異常なファイルの拒否試験は、モデルや検査手順の誤りを見つけるための試験です。一般定理の証明は [Theorems.antt](Theorems.antt) からたどれます。
