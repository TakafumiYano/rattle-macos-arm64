# Rattle 由来のコード

[Anthropic PBC の Rattle](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56) を Apple Silicon 向けに移植しました。参照コンパイラと AnTT のソースはセットアップ時にこのリビジョンから取得します。

- [Mach.antt](antt/Mach.antt) は RattleMini の Control と Statements.Calls の一部を基に、構造化した制御フローと macOS 向けの呼び出し処理を追加しています。
- [host.py](compiler/host.py) は作業用コピーに [対象の定義](antt/Darwin.antt) を組み込み、参照コンパイラの出力を arm64 向けコード生成に渡します。
- [Mir.antt](proof/Mir.antt) と [Stable.antt](proof/Stable.antt) は、上流の [Run.antt](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/logic/semantics/machine/tests/src/Run.antt) の実行規則に基づき、任意のステップ上限に対する実行の証拠と、成功時の終了値の一致を証明します。
- [AnTT の変更](patches/antt-mac-build-id.patch) は macOS で動作中の実行ファイルを読み、キャッシュを識別するための値を計算します。

Rattle © 2026 Anthropic PBC · [Apache License 2.0](licenses/Rattle-LICENSE) · [Rattle の告知](licenses/Rattle-NOTICE) · [構成要素の告知](licenses/Rattle-components-NOTICE)
