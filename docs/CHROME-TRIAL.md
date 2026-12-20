# Chrome ウェブストア初回登録の入力案を確認する

日本語と英語の2言語で、無料・全地域を選んだ場合のローカル試運転。実際の配布範囲は本人に確認する。ストアへの接続、登録、宣誓、提出、公開は行わない。

```sh
python3 delivery/chrome_listing.py /path/to/repo --visibility public --regions all --price free
```

- extension/manifest.json と各言語の messages.json を正本にする。store/listing.ja.md は「名前」「短い説明」「詳しい説明」、英語版 listing.en.md は Name、Short description、Detailed description をレベル2の見出しにする。
- store/screenshots/ 直下が既定言語、もう一方は言語コードのサブフォルダに置く。PNG のみ対象。store/icon-128.png と任意の promo-small-440x280.png も確認する。
- store/dashboard.md の形式はテストのサンプルを参照する。申告の真偽、ポリシーの公開状況、実画面の必須欄は別途確認する。連絡先や資格情報を含む原稿を渡さない。
- [掲載情報](https://developer.chrome.com/docs/webstore/cws-dashboard-listing) と [カテゴリ](https://developer.chrome.com/docs/webstore/best-practices) に従い、旧 Photos は Art & Design を候補とする。元の記載も保持する。
- [プライバシー](https://developer.chrome.com/docs/webstore/cws-dashboard-privacy) と [データの取扱い](https://developer.chrome.com/docs/webstore/program-policies/user-data-faq) を照合する。端末内で扱うデータを含め、選択候補と宣誓文を分けて出力する。宣誓は本人が行う。
- [配布](https://developer.chrome.com/docs/webstore/cws-dashboard-distribution) と任意のテスト手順を確認し、[審査への送信](https://developer.chrome.com/docs/webstore/publish) の手前で止める。初回の実登録には [ダッシュボード](https://developer.chrome.com/docs/webstore/api) が必要。

各リンクはストア運営者の資料。2026-12-19 確認。

## QA からまとめて試運転する

信頼済みのローカル Git リポジトリでのみ使う。最低対応版の Chrome for Testing をあらかじめ用意する。既存の作業ファイルや dist は使わず、指定した出力先にローカル HEAD のコピーを作成する。未コミット変更は含まれない。コピーには Git 履歴が含まれるため、出力先全体を外部へ渡さない。

```sh
python3 delivery/chrome_rehearsal.py /path/to/repo /path/to/artifacts --minimum-chrome /path/to/chrome --visibility public --regions all --price free
```

npm ci は依存関係の取得にネットワークを使うことがある。test、check、test:browser、test:ux、test:security、test:compat、package の各 npm script を順に実行し、test:compat だけ最低対応版を指定する。実際の版は互換性テスト内で検証すること。進捗は qa.log に残る。ZIP と extension/ が一致し掲載原稿の検査が通ると trial.json ができる。これはローカル検証の結果で、ストアの受付状況は未確認。

## 既存のドラフトを実ストアで更新する

本人がZIPのアップロードと下書き保存を承認しているときに使う。対象は日本語表示のダッシュボードにある、日英の掲載素材が入力済みの未公開ドラフト。以前の ImageCrate では、登録画面が出たアカウントと既存の投稿者を管理するアカウントが別だった。同じ名前で新規登録する前に、登録済みの投稿者のアイテム一覧を確認する。

1. ログイン済みの内蔵ブラウザを使用する。事前に対象タブを開く必要はない。
2. 試運転で確認したソースと ZIP だけを指定する。

   ```sh
   python3 delivery/launchtower.py chrome-draft /path/to/repo /path/to/release.zip
   ```

   ブラウザ手順は [開発者ダッシュボード](https://chrome.google.com/webstore/devconsole) を新規タブで開き、Google アカウントメニューに表示された同じストアの切替リンクをたどる。登録画面を飛ばし、アイテム名・ドラフト状態・投稿者とアイテムのリンクを照合する。一意に特定できた場合だけ日英の概要を確認し、一致後に ZIP を送る。アカウント番号の推測やメールアドレスの記録はしない。未登録のみ、同名の別候補、複数投稿者を持つセッション、複数ページの一覧、メニューの確認不能時は送信前に停止する。本人確認は本人に戻す。従来どおり手動で確認した対象タブを1つ開いて `--publisher PUBLISHER_ID --item ITEM_ID` を両方指定することもできる。

3. 返ったJSONの `chrome_draft.browser_script` を Codex の `cua_repl` で実行する。これはブラウザツールに渡すスクリプトで、ページの開発者コンソールには貼らない。コマンドの実行とブラウザ手順の実行は各1回で済む。表示中のアイテムを名前とIDで照合し、パッケージをアップロードしてドラフト CRX のリビジョンと版を確認する。日英の詳しい説明とカテゴリを下書き保存し、ページを開き直して照合する。
4. 結果が `draft_verified` なら掲載文・カテゴリとパッケージを読み戻し済み。 `draft_saved_with_differences` は保存済みで、既存のプライバシー申告や配布に確認を要する差分が残っている。画像は既存の日英スクリーンショットの枚数を比較する。既定で画像、申告、配布の設定は保持する。宣誓は本人が行う。
5. 版が変わっても main.crx の URL 末尾の番号が変わらない場合がある。この番号は途中の変更検知と再開時の照合に使う。番号の変化にかかわらず、再開時も含め毎回、ブラウザ手順がドラフト CRX を取得し、Launch Tower が開いたこのMacの一時照合ページに渡す。CRXと元のZIPが一致すれば同じブラウザ手順で保存・読み戻しまで進む。Googleが追加した検証ファイルと正規の更新URLだけを照合から除外する。照合ページはループバック接続専用で、検査記録の受領後か、起動から5分経過した時点で終了する。
6. 中断時はZIPを直ちに再送しない。確認済みのリビジョンがあれば `--resume-revision` を付けて再開できる。現在のドラフト CRX を取得できる場合は `--resume-crx` も付けると、再開手順を生成する前に内容を照合できる。

本人確認・登録・支払い・宣誓のほか、既存アイテムがない場合やダッシュボードの表示が異なる場合は停止する。ブラウザ手順には審査提出・公開の操作がない。公開中のアイテムを更新するには、別の手順と新しい版番号が必要になる。参照したストア公式資料は [既存アイテムの更新](https://developer.chrome.com/docs/webstore/update)。

### 提出前の検査と証跡

CLI の `chrome_draft.evidence` は実行ごとに新しい JSON を指す。ZIP 横の `chrome-evidence/` に保存し、`--evidence-dir` で変更できる。Git 管理外を推奨。生成後すぐに実行する。ローカル照合ページは CRX を一度だけ受け取り、検査結果も一度だけ保存する。生成時は pending、CRX が一致すると両ファイルの SHA-256 が残る。最終記録には版、対象 ID、番号、実際に保存した言語、確認画面、差分数、警告の分類、停止段階と UTC 時刻を含む。画面全文・入力値・認証情報は保存しない。

- `preflight: passed` は保存後の読み戻し、日英のアイコン有無・画像枚数、プライバシー、販売地域、テスト手順、パッケージ、ステータスの表示検査が完了し、検出した差分や警告がなく「審査のため送信」が有効。ボタンは押さない。画像の内容、申告の真偽、送信操作後の検証や審査結果は保証しない。
- `attention` は差分や画面上の警告、必須テキスト欄の空欄、無効な入力、送信ボタンの無効・不明など。issues は画面と種別を示す。テスト手順は認証欄の内容やページ全文を取得せず表示上の入力エラーとアラートを調べる。
- `incomplete`、pending のまま、またはブラウザの `evidence_failed` は完了扱いにしない。再送前にダッシュボードと保存済み記録を調べる。

### 掲載画像の追加

確認済みの素材を送る場合は `--upload-images` を付ける。アイコン、任意の小型プロモーション画像、日英のローカライズ版スクリーンショットが対象。既存のスクリーンショットは原稿の先頭から順に登録済みとみなし、末尾の不足分を追加する。既存画像の削除・同数の差し替え・並べ替えはしない。再読み込み後は画像の有無と枚数を確認する。内容の一致は保証しない。証跡の `images_added` は追加操作後に表示を確認した枠を示す。

### プライバシーの反映

本人が確認した store/dashboard.md に限り `--apply-privacy` を付ける。単一用途、表示されている必須の権限理由、ポリシー URL とデータ種別9項目の差分を入力し、変更時に保存して再読み込みする。ImageCrate の画面にない optional_host_permissions とリモートコードの欄は操作しない。リモートコードなしの原稿のみ対応。本人の宣誓は読み取りに限定し、未確認なら attention を返す。証跡の saved に privacy があれば保存済み。

### 配布設定の反映

一般公開・全地域・無料の指定がある場合のみ `--apply-distribution public-all-free` を付ける。未公開ドラフトの「販売地域」で、料金なし・公開・すべての地域を選択する。全地域の状態が不明なときは切り替えない。変更時は下書き保存し、再読み込み後に3項目を再確認する。証跡の saved に distribution があれば保存済み。「公開」は配布先の選択で、審査送信・公開の実行は含まない。

3項目とも承認済みの場合の実行例

```sh
python3 delivery/launchtower.py chrome-draft /path/to/repo /path/to/release.zip --upload-images --apply-privacy --apply-distribution public-all-free
```

## 初回アイテムの作成（A2）

本人が初回作成を明示した場合に限り、上の chrome-draft に `--create-new` を付ける。ID 指定や再開とは併用できない。通常の探索が失敗しても作成には切り替えない。
日本語の投稿者一覧が一意で、アーカイブを含む全件の件数と表示名を確認でき、日英の名前に一致・包含する候補がない場合にだけ新しいアイテムを追加する。ページ分割や空であると明示されない空画面では停止する。改名前の別名や同時操作は検出できないので、既存アプリの移行や並行実行には使わない。
ZIP は一度だけ送り、遷移先の投稿者・アイテム・ドラフト表示を確認して CRX 照合へ進む。作成結果が不明なら再送せず一覧を確認し、作成済みなら通常の更新手順を使う。本人の宣誓・審査提出・公開は行わない。

## フォルダから提出直前まで（A6）

信頼済みの上記 npm プロジェクトで、掲載原稿・画像・申告・一般公開・全地域・無料と実ストア下書きの更新が確認済みの場合に使う。最低対応版 Chrome for Testing の実行ファイルを Launch Tower の作業領域の `chrome-browsers/<メジャー番号>/chrome` に置く。既存の実行ファイルへのシンボリックリンクも使える。

```sh
python3 delivery/launchtower.py chrome-go /path/to/repo
```

1. 未コミット変更を検出すると停止する。HEAD のコピーで QA、ZIP 作成と照合、掲載素材検査を通し、QA 後も同じ HEAD であることを確認する。出力は作業領域の chrome-runs 以下に毎回分ける。作業領域に空白など URL エンコードされる文字がある場合は、npm スクリプトのパス誤認を避けるため `~/.launchtower/chrome-runs` に分ける。
2. このコマンドは実際に Chrome を開き、既存の未公開ドラフトに ZIP を送信する。通常版 Google Chrome と Node.js 20 以上、npm が必要。ブラウザ操作用の playwright-core はアプリの依存関係から分離し、固定版の整合性を検証して一時配置する。作業領域の `chrome-store-profile` は登録済みの Google アカウント1つだけで使う。初回・期限切れ時は自動操作を終了して Mac の Google Chrome を通常起動する。本人がログインし、一覧が開いたらこの専用 Chrome だけを ⌘Q で終了する。CLI はそのまま認証状態を再確認し、自動で続行する。本人確認は30分以内を目安に済ませる。他のプロファイルの Cookie は移さない。専用プロファイルは共有、コミット、証跡へのコピーをしない。
3. 名前・ID・日英の概要を確認後、既存ドラフトにパッケージを送り、画像の不足分と申告・配布の差分を反映する。ローカル照合ページは本人確認を含め最長35分。処理後に専用 Chrome は閉じる。成功は終了コード0、`draft_verified`、`draft.preflight` が `passed` の場合。出力の `evidence` に QA のコミット・実行項目、CRX 一致、7画面の読み戻しを記録する。宣誓不足や不明な結果では停止し、自動再送しない。審査送信ボタンは押さない。
4. 従来のブラウザ手順だけを生成する場合は `--prepare-only` を指定する。この場合だけ `browser_pending` を返す。初回作成は本人が別途明示したときに限り `--create-new` を指定する。
