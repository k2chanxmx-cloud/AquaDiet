
# AquaDiet v1

水色UIの、体重・食事・運動・筋肉痛・AIコメントをまとめるPWAです。

## 1. Supabase
SupabaseのSQL Editorで `schema.sql` を実行してください。

## 2. 環境変数
Renderに以下を設定します。

- `SUPABASE_URL`
- `SUPABASE_KEY`
- `OPENAI_API_KEY`
- `OPENAI_MODEL=gpt-5-mini`

## 3. Render
Build Command:
`pip install -r requirements.txt`

Start Command:
`gunicorn app:app --timeout 120`

## 主な機能
- 日別の体重記録
- 前回測定比
- 食事行の追加・削除
- 朝食 / 昼食 / 夕飯 / 夜食 / 間食プルダウン
- 食事ごとの「嘔吐した」チェック
- 腹筋 / 腹斜筋 / スクワット / ジム / パーソナル
- 運動メモ
- 筋肉痛の筋肉名タグ
- AIコメント
- キャラクター画像をCSSでシルエット表示
- 履歴
- 体重グラフ
- PWA

## 補足
v1は1ユーザー用のシンプル構成です。
公開URLを他人に知られる可能性がある場合は、次版でログイン/PINを追加してください。


## v1.1変更
- UIをグリーン系に変更
- キャラクターを最新WEBP画像へ差し替え
- キャラクターをカラー表示
- AIコメントのjson importエラーを修正

## v1.2変更
- キャラクター表示を大きく調整
- AIコメント吹き出しを拡大
- AIコメントを180〜320文字程度に拡張
- 「記録を保存」で保存後にAIコメントを自動生成
- 「AIコメントをもらう」単独ボタンを削除


## FINAL版
- iPhoneホーム画面から起動してもSafari（browser mode）で開く仕様
  - standalone PWAで発生したソフトキーボード不具合回避のため
- 食事追加ボタンは食事一覧の下
- 過去日付はページ再読み込み方式
- 保存後にAIコメントを自動生成
- AIコメントは約800〜1000文字
- あきおちゃん口調設定を反映
- OpenAI API timeout 150秒 / Gunicorn timeout 180秒
- Service WorkerはAPI通信をキャッシュしない


## FULL FINAL v2
- iPhoneホーム画面からSafari（browser mode）で開く仕様
- 保存後にAIコメント自動生成
- AIコメントは300〜500文字・5〜8文
- AIコメント欄は内容に合わせて縦に自動伸長
- OpenAI timeout 150秒 / max_output_tokens 1200
- Gunicorn timeout 180秒
- Service WorkerはAPI通信をキャッシュしない


## FULL FINAL v3
- AIコメントは300〜500文字・5〜8文のまま
- max_output_tokensを3000へ拡張
- reasoning effortをminimalへ設定
- output_textが空の場合、OpenAIレスポンス状態をRenderログへ出力


## v4 ツイート機能
- 下部メニューに「ツイート」を追加
- 当日の体重 / 朝昼夜 / 間食 / 夜食 / 運動 / 筋肉痛から140字以内で自動生成
- 手動編集 / 再生成 / 保存 / コピー
- 日付ごとにtweet_logsへ保存
- 過去90件を一覧表示

### 既存Supabaseへの追加
`schema.sql` 末尾に追加された `tweet_logs` のCREATE TABLE文をSQL Editorで実行してください。


## v4.1
- ツイート末尾に `#じゃない方ダイエット` を必ず追加
- ハッシュタグ込みで140字以内に自動調整
- 手動編集後に保存してもハッシュタグを末尾へ固定


## v5 トレーニングUI
- トレーニングに「ランニング」を追加
- 食事と同じ「行追加」UIへ変更
- 種目ごとに回数を入力
- ランニングだけ単位を「分」に自動切替
- 種目ごとに任意メモを保存
- AIコメントとツイートにも回数/分を反映

### Supabase
既存DBの場合は `schema.sql` 末尾の v5 用 ALTER TABLE を SQL Editor で実行してください。


## v5.1
- あきおちゃんAIがトレーニングの amount / unit を正式な回数・時間として優先
- memo は補足扱い
- コメント内で「腹筋60回」「ランニング30分」など具体的な数値に触れるよう強化


## v5.2
- 「今日のメモ」を追加
- daily_logs.daily_memo に日付ごと保存
- あきおちゃんAIが daily_memo も参照
- トレーニング初期値を「種目を選択」に変更
- 回数/時間・メモが空のトレーニング行は保存しない
- 何も運動していない日に腹筋をしたと誤認しないよう修正

### Supabase更新
既存DBでは `schema.sql` 末尾の v5.2 用 ALTER TABLE を SQL Editor で実行してください。


## v5.3
- あきおちゃんコメントからDB/JSON/APIの内部項目名を封印
- daily_memo → 「今日のメモ」等の自然な表現
- amount / unit → 「腹筋60回」「ランニング30分」等の自然な表現


## v5.4
- 「記録だけ保存」ボタンを追加
- 「あきおちゃんにコメントしてもらう」ボタンを分離
- 朝に体重だけ保存してもAIを呼ばない運用が可能
- 食事未入力を「食べていない」とAIが断定しないようプロンプト強化


## v5.5
- 「パーソナル」→「キックボクシングジム」へ変更
- 既存記録もSQLで自動移行


## v6 カロリー分析
- 食事を「食事カード > 食品1品1行」UIへ変更
- 食品ごとに食品名とg数を入力
- 「記録だけ保存」でもカロリー分析を実行
- 一度分析した食品は `food_calorie_master` に保存して次回から再利用
- 未登録食品だけOpenAIで100gあたり推定kcalを分析
- PFC計算なし
- あきおちゃんカードの上に食品別・食事別・1日合計のカロリー表を表示
- `daily_logs.total_calories` にその日の総カロリーを保存
- あきおちゃんも食品のg数・推定カロリー・総カロリーを参照
- 嘔吐記録があってもカロリーを差し引かない

### Supabase更新
既存DBの場合は `schema.sql` 末尾の **v6: 食品ごとのカロリー分析** をSQL Editorで実行してください。


## v6.1 食品単位
- 食品量を `量 + 単位` で入力
- 単位: g / ml / 個 / 枚 / 本 / 杯 / 食
- g と ml は100単位あたりの推定kcalをDB保存
- 個 / 枚 / 本 / 杯 / 食 は1単位あたりの推定kcalをDB保存
- 例: 目玉焼き 1個、食パン 1枚、牛乳 200ml に対応
- カロリーマスタは「食品名 + 単位」で再利用

### Supabase更新
既存DBでは `schema.sql` 末尾の **v6.1: 食品量の単位対応** をSQL Editorで実行してください。
