# 最初の作品一覧を開く

[English](getting-started.md)

## 準備する

Windows、macOS、Linux のいずれかに Python 3.11 以降と Chromium 系のブラウザを用意します。リポジトリの **Code → Download ZIP** から取得して展開し、`config.example.toml` のあるフォルダでターミナルを開いてください。以下のコマンドはすべてこのフォルダで実行します。Python のコマンド名が `python3` の環境では、`python` を読み替えてください。

外部 Python パッケージのインストールは不要です。`ffprobe` にパスが通っていれば動画のサイズや長さ、フレームレートを取得できます。`ffmpeg` があれば、一覧用の JPEG サムネイルも生成します。

## 出力フォルダを登録する

初回だけ、次のコマンドで設定例を既定の場所にコピーします。保存先が表示されます。すでにファイルがある場合は上書きせずに終了するので、そのファイルを開いてください。

```sh
python -c "from pathlib import Path; from betayaki.config import default_path; p = default_path(); p.parent.mkdir(parents=True, exist_ok=True); print(p); p.open('xb').write(Path('config.example.toml').read_bytes())"
```

| OS | 設定ファイルの既定の場所 |
|---|---|
| Windows | `%APPDATA%\betayaki\config.toml` |
| macOS | `~/Library/Application Support/betayaki/config.toml` |
| Linux | `$XDG_CONFIG_HOME/betayaki/config.toml`。環境変数が未設定なら `~/.config/betayaki/config.toml` |

コピーしたファイルをエディタで開き、冒頭の `locale` を `"ja"` にします。最初に台帳を作るときに、不合格の理由もこの言語で登録されます。設定例の `[[roots]]` を、自分の出力フォルダに合わせて書き換えます。

```toml
[[roots]]
name = "outputs"
path = "/outputs"
subject_depth = 1
aliases = ["C:/outputs"]
```

- **ルート**は出力フォルダに付ける名前です。例では `/outputs/project/still.png` を、ルート名 `outputs` と相対パス `project/still.png` の組で記録します。フォルダを移したときは名前を保ったまま `path` を変更します。
- **被写体**は作品をまとめて見るための分類です。`subject_depth = 1` なら、ルート直下のフォルダ名（例では `project`）を使います。すべて同じ分類にするには、そのルートに `subject = "series"` を指定します。
- **フォルダ**で一覧を絞り込み、統計で合格率を比較できます。既定の設定では、`project/v2/image.png` の被写体は `project`、フォルダは `v2` です。被写体を固定するとルート直下から数えます。`folder_depth = 2` で2階層を使い、`0` で無効にできます。深さを変更した後は `python -m betayaki import --full` で登録済みの作品にも反映できます。
- **別名**は、ほかの環境で記録されたパスを読み替えるために使います。上の例では `C:/outputs/project/still.png` も同じ画像を指します。`path` にはサーバーから実際に開けるフォルダを指定してください。

## 取り込んで作品一覧を開く

```sh
python -m betayaki init
python -m betayaki import
python -m betayaki serve
```

表示された URL をブラウザで開きます。[既定の作品一覧](http://127.0.0.1:8095/)

対応する PNG の生成情報や生成記録を読み取ります。設定が見つからない画像は取り込みをスキップします。作品が増えたら `import` を再実行してください。変更のないファイルは読み飛ばし、以前のレビューは台帳に残ります。サーバーを止めるには Ctrl+C を押します。

別の設定を使う場合は、サブコマンドの後に `--config` と設定ファイルのパスを指定します。設定は `--config`、環境変数 `BETAYAKI_CONFIG`、OS の既定の場所の順に探します。

## キーボードでレビューする

作品一覧を絞り込んでから「レビュー」を選ぶと、その条件に合う未レビューの作品から始まります。一覧では Tab でコマにフォーカスし、矢印キーで移動、Enter で開けます。

| レビュー中のキー | 操作 |
|---|---|
| `1` | 合格にして次へ |
| `2` | 不合格を選び、理由を表示 |
| 理由に表示された英字 | 理由を付ける・外す。長尺動画では、その時点の区間に理由が付きます。 |
| Enter | 判定を確定して次へ |
| ← / → | 判定せずに前後の作品へ |
| `u` | 直前の判定を取り消し、その作品に戻る |
| Escape | 入力欄を離れ、ショートカットに戻る |
| Space、`,`、`.` | 長尺動画の再生・一時停止、前の区間へ、次の区間へ |

## 集計を読む

「統計」の「概要」では、日ごとの評価件数やよくある不合格理由を確認できます。「生成条件」は設定の組み合わせ別に結果をまとめます。「要素別」では、あるタグやモデルなどを使った場合と使わなかった場合の合格率と、その差（ポイント）を比べます。合格率を見るときは評価件数も確認してください。「比較」は作品同士の対戦結果、「テンプレート」はセグメント構成ごとの長尺動画の成績をまとめたものです。[既定のサーバーで統計と各項目の説明を開く](http://127.0.0.1:8095/#statistics)

## 台帳をバックアップする

作品の登録情報、レビュー、比較結果は、既定では設定ファイルの隣にある SQLite データベース `betayaki.sqlite` に入っています。サーバーを停止し、取り込みも終了してから、台帳をバックアップ先にコピーします。設定ファイルと自作のインポーターも一緒に保存してください。元の画像や動画は別途バックアップします。復元するときは betayaki を停止し、台帳を `ledger_path` の場所に戻してから、各ルートのパスを確認します。
