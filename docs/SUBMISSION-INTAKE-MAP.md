---
title: 提出項目と最初の質問の対応表
description: App Store Connect と Google Play Console で審査提出までに入力・判断する項目を、最初に聞く質問、保存先、反映方法、現状の対応状況に対応づけた設計文書。
---

# 提出項目と最初の質問の対応表

目的は「提出に必要な情報を最初にすべて聞き、それを参照しながら、確認を挟まずに審査直前まで進める」ことです。この文書は、その第一歩として、ストアの画面で入力・判断する項目を1つずつ洗い出し、どの質問で先に聞き、どこに保存し、どう反映するかを対応づけます。設計文書であり、`delivery/` と `desktop/` の実装はこの文書では変えていません。

- 確認日: 2026-12-07（出典はすべてこの日に取得）
- 対象: App Store Connect（iOS / macOS）と Google Play Console（Android）
- 根拠の扱い: ストアの必須項目は、各ストア運営者の公式ページを取得して読んだものだけを書きます。読めなかったもの、読んだページに書かれていなかったものは「未確認」とし、推測で埋めていません。運営者のページはそのストアの規則の一次情報であり、法令については Priority 1 の情報源を上書きしません。

## 1. 読み方

| 列 | 意味 |
|---|---|
| 必須・条件 | 公式ページの記載。「必須」「条件付き（条件）」「任意」「記載なし」「未確認」 |
| 最初に聞く質問 | `start` で聞く質問の案。「聞かない」は、ソースや他の回答から決まるもの |
| 保存先 | 回答の置き場所の案。記号は 2 章 |
| 反映 | `API` は公式リファレンスに設定用の項目がある。`ブラウザ` は画面でエージェントが入力する。`本人` は本人だけが行う。`ビルド` はアプリのソースや成果物で決まる |
| 推定 | アプリのソースから下書きを出せるか。「可」でも、確定は本人の確認が要る |
| 現状 | `済` 聞いて反映もする。`一部` 聞くが反映しない、または反映するが聞かない。`未` どちらもない |
| 出典 | 6 章の記号 |

「反映」が `API` でも、Launch Tower が今その API を呼んでいるとは限りません。今呼んでいるかどうかは「現状」に書きます。

## 2. 保存先の設計

回答は、秘密かどうかで置き場所を分けます。

| 記号 | 置き場所 | 入れるもの | 入れないもの |
|---|---|---|---|
| P | プロファイル（アプリ単位、`targets.<platform>`） | 版をまたいで変わらない選択。対象ストア、ID、既定の言語、カテゴリ、アカウント種別など | URL、連絡先、認証情報 |
| R | 版の設定（`release-*.json`） | 版ごとの条件。価格、地域、公開方法、初回か更新か | 同上 |
| D | 申告票（新設の案。原稿フォルダの `declarations.json`、ストア共通） | 広告、データの種類と用途、年齢の質問への回答、暗号化、権利、UGC、AI、アカウント作成の有無、ログインの要否など、はい・いいえと選択肢で答えるもの | 自由記述の連絡先、認証情報 |
| M | 原稿フォルダ（`<metadata>/<locale>/*.txt` と `review_information/notes.txt`） | 掲載文、公開URL（プライバシーポリシー、サポート、マーケティング、アカウント削除）、審査メモ、著作権表示 | 認証情報、非公開の連絡先 |
| S | 秘密の参照（値は保存しない） | 審査用ログイン情報、審査連絡先、公開用サポートメール。保存するのは「環境変数の名前」か「パスワード管理の項目名」だけ。値は実行時に認証ランナー経由で渡すか、入力の直前に本人から受け取る | 値そのもの |
| X | 保存しない | 本人だけが行う手続きの状態は、観測した結果だけを `requirements` の条件として記録する | 契約書、税務、口座、身分証 |

設計上の決まり:

1. 認証情報と連絡先は、質問票の回答として平文で保存しません。今の `start` と `intake` が連絡先・URL・認証情報らしい文字列を拒否する動作は維持します。
2. 公開URLは秘密ではないので M に置きます。今も `support_url.txt` などは M にあります。`start` はURLを受け取らないままにし、M に書く手順を案内します。
3. 審査用ログイン情報は S です。Apple の審査連絡先が今 `LAUNCHTOWER_REVIEW_CONTACT_*` の環境変数で渡されているのと同じ形にそろえます。
4. D は Apple と Play で共通の1枚にし、ストアごとの形式（Apple の年齢質問、Play の Data safety）への変換は反映側が行います。今の `apple_declarations.json` は D に吸収します。

## 3. 点検で確かめた現状

依頼時の点検結果を `main`（`2cdfe56`）のコードで確かめ直しました。

| 点検結果 | 確認 | 根拠 |
|---|---|---|
| 質問は `start`、`intake`、原稿フォルダ、環境変数、`store-ids` に分かれている | そのとおり。ただし `start` の質問は 15 問ではなく、10 回に分けた 27 問（条件で出ないものを含む） | `delivery/start.py` の `ROUNDS` |
| `intake` の広告・データ・年齢・権利・審査アクセスはストアに反映されない | そのとおり。再確認の判定（指紋）と承認前の一覧にだけ使われる | `delivery/launchtower.py` の `contexts`（`DECLARATIONS` を指紋に足すだけ） |
| 年齢と暗号化は `apple_declarations.json` に二重入力 | そのとおりだった（7 章の 2 で、当てはまる内容がない場合は申告の回答から作るようにした）。`intake` の `age`・`encryption` とは別に、このファイルの `ageRating`・`usesNonExemptEncryption` を読む。雛形と説明はない | `delivery/stores.py` の `apple_declarations_from_pack` |
| 申告の未回答は `intake` を一度保存するまで指摘されない | そのとおりだった（7 章の 2 で、保存前でも指摘するようにした）。`saved_at` があるときだけ未回答を数える | `delivery/launchtower.py` の `snapshot` |
| `start` が作る版の設定に `metadata` と `pack` がない | そのとおりだった。7 章の 1 で対応済み | `delivery/start.py` の `files` |
| `metadata` がないと `sync_apple_terms` / `sync_apple_pack` は何もしない | そのとおりだった。7 章の 1 で、設定しなかった項目と理由を `skipped` で返すようにした | `delivery/launchtower.py` |
| 審査用ログイン情報の保存先も反映処理もない | そのとおりだった。2026-12-07 に対応（7 章の 3）。値は保存せず、環境変数から Apple へ反映する | `delivery/stores.py`、出典 AA |
| Apple の反映はアプリ名・サブタイトル・プライバシーURL・カテゴリを送らない | そのとおりだった。2026-12-07 に対応（7 章の 5）。`draft` がアプリ情報として送る | `delivery/stores.py` の `sync_draft` |
| 有料の価格は設定しない | そのとおり。無料だけ設定し、有料は公式画面へ案内する | `delivery/stores.py` の `sync_free_price` |
| 日本語だけのアプリ名を `start` が拒否する | そのとおりだった。2026-12-07 に対応（7 章の 4）。内部の ID は名前か Bundle ID の末尾から作る | `delivery/start.py` の `slug` と `clean` |
| Bundle ID は全ストア共通の1つ | そのとおりだった。2026-12-07 に対応（7 章の 4）。両方のストアを選ぶと Android のパッケージ名を別に聞く | `delivery/start.py` の `files` |
| 掲載言語の既定は `ja` | そのとおりだった。2026-12-07 に対応（7 章の 4）。`start` が掲載する言語を聞き、ストアごとのコードで `locales` に入れる | `delivery/launchtower.py` の `locales` |

追加で分かったこと:

- Play 側の反映（`stage_edit`）は、アプリ名・短い説明・詳しい説明・画像・AAB・トラックだけでした。2026-12-07 に連絡先、リリースノート、タブレット枠、Data safety の送信を追加しました（7 章の 6）。
- Apple の審査連絡先は環境変数で渡す別コマンドで、`start` の「連絡先メールの方針」とつながっていません。

## 4. 対応表

### 4.1 アカウントと契約（本人だけが行う。先に状態を聞く）

| 画面／項目 | 必須・条件 | 最初に聞く質問 | 保存先 | 反映 | 推定 | 現状 | 出典 |
|---|---|---|---|---|---|---|---|
| Apple: Developer Program への加入 | 必須。組織は D-U-N-S が必要。年 99 USD（地域で異なる）。審査の日数は未確認 | 加入済みか | P | 本人 | 不可 | 済（`apple_account`） | F |
| Apple: 最新の契約への同意 | 必須。Account Holder が同意するまでアプリを追加できない | 同意済みか（Account Holder は誰か） | X | 本人 | 不可 | 一部（`intake` の `account_setup` で版ごとに聞く。`start` では手順の表示だけ） | A3 |
| Apple: Paid Apps Agreement、税務、銀行口座 | 条件付き（有料アプリかアプリ内課金がある場合）。同意は Account Holder だけ | 有料または課金の予定があるか。あるなら契約・税・口座は済みか | X | 本人 | 不可 | 未 | A10, A12 |
| Apple: DSA のトレーダー申告 | 必須（EU に配信しなくても申告が要る）。トレーダーなら住所・電話・メール | トレーダーか、そうでないか、未定か | P（区分だけ）。連絡先は S | 本人（申告）、ブラウザ（確認） | 不可 | 未 | A13 |
| Play: 開発者アカウント（個人か組織か） | 必須。個人から組織へは変更可、逆は不可 | 個人、組織、未作成のどれか | P | 本人 | 不可 | 済（`play_account`） | G13 |
| Play: 本人確認、D-U-N-S（組織）、実機での確認（新規の個人） | 必須。確認が済むまでアプリを提出できない | 本人確認は済みか | X | 本人 | 不可 | 未 | G13 |
| Play: 公開される開発者情報（メール、組織は電話も） | 必須 | 公開してよいアドレスの方針 | P（方針だけ）。値は S | 本人 | 不可 | 一部（方針は `contact_public` で聞く） | G13 |
| Play: DSA のトレーダー申告 | 必須（全アカウント。期限 2027-02-01、新規は作成直後） | Apple と同じ質問を共用 | P（区分だけ） | 本人 | 不可 | 未 | G17 |
| Play: 支払いプロファイル | 条件付き（有料アプリ、アプリ内商品、定期購入） | 有料または課金の予定があるか。あるなら設定済みか | X | 本人 | 不可 | 未 | G11, G16 |
| Play: 個人アカウントのクローズドテスト（12 人、14 日連続） | 条件付き（2023-11-13 以降に作成した個人アカウント） | テスターの方針と人数 | P | ブラウザ（リスト作成）、本人（人集め） | 不可 | 済（`tester_plan` ほか） | G14 |
| Play: 製品版アクセス申請の質問（テストの様子、対象ユーザー、価値、想定インストール数、変更点、準備の根拠） | 条件付き（上と同じ） | テスト後に聞く。対象ユーザーと価値の説明だけは最初に聞ける | D（文章は M） | ブラウザ | 一部可（README から下書き） | 未 | G14 |

### 4.2 アプリの作成（作成後に変えられないものを先に確定）

| 画面／項目 | 必須・条件 | 最初に聞く質問 | 保存先 | 反映 | 推定 | 現状 | 出典 |
|---|---|---|---|---|---|---|---|
| Apple: Platforms | 必須 | 対象ストア | P | ブラウザ（API にアプリ作成はない） | 可 | 済 | A3, AA |
| Apple: Name（2〜30 文字、言語ごと） | 必須 | ストアに出すアプリ名（言語ごと） | M | 作成時はブラウザ。以後は API（`AppInfoLocalization.name`） | 可 | 済（`name.txt` を `draft` が反映する。新しい言語も追加する） | A2, A3, AA |
| Apple: Primary Language | 必須。いつでも変更できる | 既定の言語 | P | ブラウザ。以後は API（`primaryLocale`） | 可 | 済（`locales` の先頭に入る。「いつでも変更できる」と案内する） | A2, AA |
| Apple: Bundle ID | 必須。ビルドのアップロード後は変更できない | Bundle ID（ストアごとに分けるか） | P | ブラウザ | 可 | 済（Android のパッケージ名を別に持てる） | A2, A3 |
| Apple: SKU | 必須。追加後は変更できない。顧客には見えない | SKU（既定値を提案） | P | ブラウザ | 不可 | 済（`sku` を聞き、形式を検査し、確認表に出す。入力はブラウザ） | A2, A3 |
| Apple: User Access（Full / Limited） | 必須 | 聞かない（個人は Full を既定） | P | ブラウザ | 不可 | 未 | A3 |
| Play: App name（30 文字） | 必須。後から変更できる | Apple と同じ質問を共用 | M | 作成時はブラウザ。以後は API（`edits.listings.title`） | 可 | 済（日本語の名前も受け付ける。掲載文として反映する） | G8, GA |
| Play: Package name | 必須。永続で再利用不可 | パッケージ名 | P | ブラウザ | 可 | 済 | G8 |
| Play: Default language | 必須。後から変更できるかは未確認（ページ間で書き方が違う） | 既定の言語 | P | ブラウザ（API に `defaultLanguage` あり） | 可 | 済（`locales` の先頭に入る。日本語は `ja-JP`） | G8, G10, GA |
| Play: App or game | 必須。後から変更できる | アプリかゲームか | P | ブラウザ | 可 | 済 | G8 |
| Play: Free or paid | 必須。一度無料にすると有料にできない | 無料か有料か | P | ブラウザ | 不可 | 済 | G8, G11 |
| Play: 作成時の連絡用メール | 必須 | 連絡先メールの方針 | S | ブラウザ（直前に本人から受け取る） | 不可 | 済（方針） | G8 |
| Play: 宣言への同意（ポリシー、米国輸出法、Play App Signing の規約） | 必須 | 聞かない | X | 本人 | 不可 | 済（手順で本人に渡す） | G8 |
| Play: Play App Signing（Google 生成鍵か自前の鍵か）とアップロード鍵 | 新規アプリは自動で登録。署名鍵の変更は公開前だけ | 署名鍵は Google 生成のままでよいか | P | 本人（鍵）、ブラウザ（確認） | 不可 | 一部（`signer_sha256` を後から登録。方針は聞いていない） | G15 |

### 4.3 ストア掲載情報

| 画面／項目 | 必須・条件 | 最初に聞く質問 | 保存先 | 反映 | 推定 | 現状 | 出典 |
|---|---|---|---|---|---|---|---|
| 掲載する言語 | Apple は言語ごとに原稿が要る。Play は翻訳の追加は任意 | 掲載する言語（複数可） | P（`locales`） | API | 可（アプリの対応言語から） | 済（`locales` を聞く。原稿フォルダも言語ごとに作る） | A1, G10 |
| Apple: Subtitle（30 文字） | 記載なし | 掲載文の書き手（下書きに含める） | M | API（`subtitle`） | 可（下書き） | 済（`subtitle.txt` を反映） | A2, AA |
| Apple: Description（4000 文字） | 必須 | 同上 | M | API | 可（下書き） | 済 | A1, AA |
| Apple: Keywords（100 バイト） | 必須 | 同上 | M | API | 可（下書き） | 済 | A1, AA |
| Apple: Promotional Text（170 文字） | 記載なし | 同上 | M | API | 可（下書き） | 済 | A1, AA |
| Apple: What's New（4000 文字） | 条件付き（2 回目以降の版で必須） | 同上 | M | API | 可（変更履歴から） | 済 | A1, AA |
| Apple: Support URL | 必須。実際の連絡先に至るURL | ページの置き場所 | M | API | 不可 | 一部（置き場所は聞く。URL を M に書く段取りが `start` の成果物にない） | A1, AA |
| Apple: Marketing URL | 記載なし | 聞かない（任意） | M | API | 不可 | 済 | A1, AA |
| Apple: Privacy Policy URL | 必須（iOS と macOS） | ページの置き場所 | M | API（`privacyPolicyUrl`） | 不可 | 済（`privacy_url.txt` を反映） | A2, A5, AA |
| Apple: Category（Primary、Secondary） | 主カテゴリは必須、副は任意 | カテゴリ（候補から選ぶ） | P | API（`primaryCategory` ほか） | 一部可（提案） | 済（`start` で ID を聞き、Apple が返す一覧と照合して反映。サブカテゴリは未対応） | A2, AA, F |
| Apple: Copyright | 必須。取得年と権利者名 | 権利者名（年は自動） | M | API（`copyright`） | 一部可（LICENSE から） | 済（権利者名を `start` で聞き、年を付けて反映。`apple_declarations.json` が優先） | A1, AA |
| Apple: Screenshots | 必須 | 対応端末（枚数の計画） | 素材パック | API | 不可（撮影が要る） | 済（照合と反映） | A1 |
| Apple: App Preview | 任意（最大 3 件） | 聞かない | 素材パック | API | 不可 | 未 | A1 |
| Apple: License Agreement（独自の EULA） | 任意。設定しなければ標準が適用 | 独自の利用規約を使うか | D。本文は M | ブラウザ | 不可 | 未 | A2, A16 |
| Play: Short description（80 文字） | 必須 | 掲載文の書き手 | M | API | 可（下書き） | 済 | G8, G9, GA |
| Play: Full description（4000 文字） | 必須 | 同上 | M | API | 可（下書き） | 済 | G8, GA |
| Play: App icon（512×512、PNG） | 必須 | 聞かない | 素材パック | API | 一部可（アプリのアイコンから作成） | 済 | G9 |
| Play: Feature graphic（1024×500） | 必須 | 聞かない（作成が要ると最初に知らせる） | 素材パック | API | 不可 | 済 | G9 |
| Play: Screenshots（端末種別を合わせて 2 枚以上。スマホは 2〜8 枚） | 必須 | 対応端末 | 素材パック | API | 不可 | 一部（スマホと 7・10 インチのタブレット。折りたたみ、TV、Wear などは送らない） | G9 |
| Play: Preview video | 任意 | 聞かない | M | API（`video`） | 不可 | 未 | G9, GA |
| Play: App category、Tags | 初期設定の作業。必須かの明言はない（未確認）。タグは最大 5 個 | カテゴリ（Apple と共用） | P | ブラウザ（API の目次に見当たらない） | 一部可（提案） | 未 | F |
| Play: Contact details の Email | 必須。ストアに表示される | 連絡先メールの方針 | S | API（`edits.details.contactEmail`）かブラウザ | 不可 | 一部（テストトラックの `draft` が環境変数の値を送る。本番はブラウザ） | G8, GA |
| Play: Contact details の Phone、Website | 任意 | 電話とサイトを載せるか | S | API かブラウザ | 不可 | 一部（同上） | G8, GA |
| Play: Release notes（言語ごとに 500 文字） | 記載なし | 掲載文の書き手 | M | API（`releaseNotes`） | 可（変更履歴から） | 一部（`release_notes.txt`。テストトラックは API、本番は `draft` が本文を返してブラウザ） | G18, GA |

### 4.4 申告（はい・いいえで答えるもの。D に集める）

| 画面／項目 | 必須・条件 | 最初に聞く質問 | 保存先 | 反映 | 推定 | 現状 | 出典 |
|---|---|---|---|---|---|---|---|
| Apple: App Privacy（収集の有無、データの種類、用途、ユーザーに紐づくか、トラッキングか） | 必須（新規と更新の提出に必要）。組み込んだ第三者のコードによる収集も対象 | データを端末の外に送るか。送るなら種類と用途。使っている SDK | D | ブラウザ（API は目次に見当たらない。未確認） | 可（依存関係とプライバシーマニフェストから下書き） | 一部（`data` を「端末内のみ／個人データは集めないが利用者の操作で外部と通信する／送る」の 3 択で聞くだけ。反映しない） | A5, A6, AA |
| Play: Data safety（収集・共有の有無、転送中の暗号化、削除の依頼手段、データの種類、用途） | 必須（クローズド、オープン、製品版）。内部テストだけなら不要。収集がなくても提出とプライバシーポリシーが要る | 上と同じ回答を共用 | D | API（`applications.dataSafety` に CSV の中身を送る）かブラウザ（CSV の取り込み） | 可（同上） | 一部（`data-safety` が CSV の形を検査して送る。回答の作成は手作業） | G2, GA |
| Apple: Age Rating の質問票 | 必須。未設定のアプリは公開できない | 質問のカテゴリごとに「なし」を既定で示し、当てはまるものだけ選ぶ | D | API（`AgeRatingDeclaration`、32 属性） | 一部可（UGC、広告、Web 表示、チャットの有無） | 一部（`age` を 3 択で聞き、別に `apple_declarations.json` を手で書く二重入力） | A7, A8, AA |
| Play: Content rating の質問票（メール、カテゴリ、質問） | 必須。未評価のアプリは削除されることがある | 上と同じ回答を共用。足りない質問だけ追加 | D。メールは S | ブラウザ（API の目次に見当たらない） | 一部可 | 一部（メールの方針だけ） | G1, G5, GA |
| Play: Target audience and content（年齢層、複数可） | 必須。先に広告の申告、ログイン手順、プライバシーポリシーが要る | 対象の年齢層。子どもを含むか | D | ブラウザ | 不可 | 一部（`age` の 3 択。年齢層の区分と合っていない） | G1, G4 |
| Apple: Made for Kids | 記載なし。審査の承認後は変更できない | 子ども向けカテゴリに出すか | D | ブラウザ（API では更新できない） | 不可 | 未 | A2, AA |
| Play: Ads（広告を含むか） | 必須 | 広告を表示するか（自社アプリの宣伝を含む） | D | ブラウザ | 可（広告 SDK の有無） | 一部（聞くが反映しない） | G1 |
| Apple: 年齢質問の Advertising | 年齢質問票の一部 | 上と共用 | D | API | 可 | 一部 | A8, AA |
| Play: 広告 ID（Android 13 以上を対象にするなら `AD_ID` 権限の宣言） | 条件付き。Play Console に入力欄はない | 聞かない | ビルド | ビルド | 可（マニフェスト） | 済（ソース監査） | G19 |
| Apple: 輸出コンプライアンス（暗号化の使用） | 条件付き（暗号化を使う場合）。書類が要るかは質問への回答で決まる | 独自または標準外の暗号を使うか | D | API（`usesNonExemptEncryption`。免除の回答だけ自動化） | 可（暗号ライブラリの有無） | 一部（`encryption` と `apple_declarations.json` の二重入力） | A9, AA |
| Apple: Content Rights（第三者のコンテンツ） | 必須 | 第三者のコンテンツを含むか。含むなら権利があるか | D | API（`contentRightsDeclaration`） | 不可 | 済（`rights` の回答から反映） | AA, F |
| アカウント削除（Apple: アプリ内から削除を始められること。Play: アプリ内の導線と Web の削除依頼リンク） | 条件付き（アプリ内でアカウントを作れる場合）。Play は Data safety の Data deletion の質問が全員に出る | アプリ内でアカウントを作れるか。作れるなら削除の導線と削除用 URL はあるか | D。URL は M | ビルド（導線）、ブラウザか API（Play の URL） | 可（認証の実装の有無） | 未 | A15, G3 |
| Play: Permissions declaration form（SMS、通話履歴などの高リスクの権限。動画での説明が必須） | 条件付き | 聞かない（マニフェストから検出して、該当時だけ聞く） | D。動画の URL は M | ブラウザ | 可（マニフェスト） | 一部（ソース監査で権限は見る。申告の準備はない） | G6 |
| Play: バックグラウンド位置情報、フォアグラウンドサービスの種類などの個別の申告 | 条件付き（背景の位置情報、Android 14 以上を対象にした FGS）。申告と動画が要る | 同上 | D | ブラウザ | 可 | 未 | F |
| Play: ニュース、行政、金融、健康のアプリ向けの申告 | 金融と健康は公開する全アプリで必須（「なし」も申告）。行政も申告が要る。ニュースは対象アプリだけ。`play-script` が画面を示す | アプリの分野 | D | ブラウザ | 一部可 | 未 | F |
| Apple: Regulated Medical Devices、韓国・中国本土・ベトナムの個別要件 | 条件付き（地域とカテゴリによる） | 配信地域とカテゴリから該当時だけ聞く | D | ブラウザ | 不可 | 未 | A2 |
| UGC、AI 機能 | Apple は年齢質問票の User-Generated Content など。Play の個別の申告は未確認 | ユーザーの投稿があるか。生成 AI を使うか | D | Apple は API。Play は未確認 | 可 | 未 | A8, AA |

### 4.5 審査用の情報

| 画面／項目 | 必須・条件 | 最初に聞く質問 | 保存先 | 反映 | 推定 | 現状 | 出典 |
|---|---|---|---|---|---|---|---|
| Apple: Sign-in required、user name、password | 条件付き（ログインが要るアプリ）。失効しないアカウントであること | ログインが要るか。要るなら審査用アカウントを用意できるか | D（要否）。値は S | API（`demoAccountRequired`、`demoAccountName`、`demoAccountPassword`） | 可（認証の実装の有無） | 済（`review-signin` と `draft`。パスワードは読み戻さない） | A1, AA |
| Play: Sign-in details（ユーザー名、パスワード、手順。最大 5 組、英語、2 段階認証を避けられること） | 条件付き（ログインや会員で制限がある場合。有料の壁の内側も対象） | 上と共用 | D（要否）。値は S。手順は M | ブラウザ | 可 | 一部（`review-signin` が手順を返す。入力はブラウザ） | G1, G7 |
| Apple: Contact（氏名、メール、電話は国番号つき） | 必須かは記載なし。いつでも編集できる | 連絡先メールの方針 | S | API | 不可 | 済（`draft` と `review-contact`。値は環境変数。`start` の手順に渡し方が出る） | A1, AA |
| Apple: Notes（4000 バイト） | 記載なし | 審査員に伝える手順があるか | M（`review_information/notes.txt`） | API | 一部可（下書き） | 一部（ファイルがあれば反映。聞いていない） | A1, AA |
| Apple: Attachment | 必須の一覧にない。ファイル形式は未確認 | 聞かない | 素材パック | 未確認 | 不可 | 未 | F |

### 4.6 価格、地域、公開

| 画面／項目 | 必須・条件 | 最初に聞く質問 | 保存先 | 反映 | 推定 | 現状 | 出典 |
|---|---|---|---|---|---|---|---|
| Apple: 価格（基準の国と価格） | 必須（審査提出の前に設定が要る） | 無料か有料か。有料なら基準の国と価格 | R | API（価格表の作成はアプリのページの目次にある。詳細ページは読めなかった） | 不可 | 一部（`start` で基準の国と価格を聞く。価格が未設定のアプリにだけ反映し、変更はしない） | A10, AA |
| Apple: 配信地域（175 の国と地域。将来の追加を含めるか） | 必須 | 全世界か、国を選ぶか | R | 設定用の API は未確認（読み取りは使っている） | 不可 | 一部（聞いて照合する。設定はしない） | A11, AA |
| Apple: 予約注文 | 任意 | 聞かない | R | ブラウザ | 不可 | 未 | A11 |
| Apple: Version Release（手動、自動、日付指定の自動） | 記載なし | 公開方法 | R | API（`releaseType`、`earliestReleaseDate`） | 不可 | 一部（手動と自動は反映。日付指定は選べない） | A1, AA |
| Apple: Phased Release | 任意（iOS だけ） | 聞かない | R | 未確認 | 不可 | 未 | A1 |
| Apple: Build の選択 | 必須 | 聞かない | R | API | 可 | 済 | A4 |
| Play: 価格（有料の場合の基準価格） | 条件付き（有料）。支払いプロファイルが要る | Apple と共用 | R | ブラウザ（API の目次に見当たらない） | 不可 | 一部（`start` で聞き、`play-script` が入力画面を示す） | G11, GA |
| Play: Countries / regions | 必須 | Apple と共用 | R | ブラウザ（API は読み取りだけを確認） | 不可 | 一部（聞いて照合する。設定はしない） | G12, GA |
| Play: 公開のタイミング（Managed publishing。初回の公開では使えない） | 任意 | 公開方法 | R | 本人 | 不可 | 一部（初回は自動で公開されうると案内する） | G18 |

### 4.7 課金

| 画面／項目 | 必須・条件 | 最初に聞く質問 | 保存先 | 反映 | 推定 | 現状 | 出典 |
|---|---|---|---|---|---|---|---|
| アプリ内課金・定期購入の有無 | — | 課金があるか。あるなら種類（消耗型、非消耗型、定期購入） | D | — | 可（StoreKit や Billing の利用） | 済（`start` で有無、商品ごとの種類を聞く。コードからの推定はしない） | — |
| Apple: 商品ごとの設定（名前、説明、価格、販売地域、Product ID をアプリと一致） | 条件付き。初めての課金は新しい版と一緒に提出する。Reference Name や審査用スクリーンショットの要否は未確認 | 商品の一覧（ID、種類、価格） | D。表示名と説明は M | ブラウザ（API はあるが使わない） | 可（コードの Product ID） | 一部（`start` で一覧を聞き、`product-script` が台本を返す） | A14 |
| Apple: App Store Server Notifications の URL | 任意 | 聞かない | M | ブラウザ | 不可 | 未 | A2 |
| Play: アプリ内商品（Product ID は変更不可、名前 55 文字、説明 200 文字、価格、有効化）。`BILLING` 権限の宣言が要る | 条件付き | 上と共用 | D、M | ブラウザ（API はあるが使わない） | 可 | 一部（同上） | G16, GA |
| Play: 定期購入（Product ID 40 文字、名前、特典、ベースプラン 1 つ以上、請求期間、国ごとの価格） | 条件付き | 上と共用。請求期間と無料試用の有無 | D、M | ブラウザ（API はあるが使わない） | 一部可 | 一部（同上。特典と無料試用は画面で本人と決める） | G16, GA |
| 定期購入の説明と利用規約のリンク（掲載文とアプリ内） | 条件付き | 聞かない（課金ありなら必須と知らせる） | M | API | 可（監査） | 済（`scripts/metadata-audit.py`） | — |

## 5. 最初に聞く質問の案（まとめ）

今の `start` の 27 問に足すのは次の 14 問です。対象ストア、ログイン、課金の有無で出し分けます。

| # | 質問 | 出す条件 | 既定・推定 | 4 章の対応 |
|---|---|---|---|---|
| 1 | 掲載する言語（複数可） | 常に | アプリの対応言語 | 4.3 |
| 2 | ストアに出すアプリ名（言語ごと。日本語可）。内部の ID は別に決める | 常に | 今の `name` | 4.2 |
| 3 | Bundle ID とパッケージ名を分けるか | iOS と Android の両方 | 同じ | 4.2 |
| 4 | SKU | Apple | アプリの ID から提案 | 4.2 |
| 5 | カテゴリ | 常に | README から提案 | 4.3 |
| 6 | 権利者名（著作権表示） | Apple | LICENSE から提案 | 4.3 |
| 7 | データを端末の外に送るか。送るなら種類と用途、SDK | 常に | 依存関係から下書き | 4.4 |
| 8 | 広告を表示するか | 常に | 広告 SDK の有無 | 4.4 |
| 9 | 対象の年齢層と、年齢質問で当てはまる内容（UGC、チャット、Web 表示、賭け事、暴力など） | 常に | 「なし」を既定 | 4.4 |
| 10 | アプリ内でアカウントを作れるか。ログインが要るか。審査用アカウントを用意できるか | 常に（後ろ 2 つは条件付き） | 認証の実装の有無 | 4.4、4.5 |
| 11 | 第三者のコンテンツ、ユーザーの投稿、生成 AI の有無 | 常に | ソースから下書き | 4.4 |
| 12 | 独自の暗号を使うか | Apple | 暗号ライブラリの有無 | 4.4 |
| 13 | 課金の種類と商品の一覧 | 課金あり | コードの Product ID | 4.7 |
| 14 | DSA のトレーダー区分、有料・課金の場合の契約・税・口座・支払いプロファイルの状態 | 常に（後半は有料か課金あり） | なし | 4.1 |

`intake` の版ごとの質問のうち、版が変わっても同じもの（広告、データ、年齢、権利、暗号化、審査アクセス）は上の質問に移し、`intake` には版ごとに変わるもの（初回か更新か、価格、地域、公開方法、実機、テスト）だけを残します。

## 6. 出典

すべて 2026-12-07 に取得しました。「読み方」の列が「一部要約」のページは、取得ツールがページの後半を要約して返したもので、原文の文言ではありません。その項目の必須・任意は、実装の前に原文で確かめ直す対象です。

### Apple

| 記号 | ページ | source_url | 読み方 |
|---|---|---|---|
| A1 | Platform version information | https://developer.apple.com/help/app-store-connect/reference/app-information/platform-version-information | 一部要約 |
| A2 | App and compliance information | https://developer.apple.com/help/app-store-connect/reference/app-information/app-information | 本文（2026-12-07 に再読） |
| A3 | Add a new app | https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app | 本文（2026-12-07 に再読） |
| A4 | Submit an app | https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-an-app | 一部要約 |
| A5 | App privacy details | https://developer.apple.com/app-store/app-privacy-details/ | 全文 |
| A6 | Manage app privacy | https://developer.apple.com/help/app-store-connect/manage-app-information/manage-app-privacy | 一部要約 |
| A7 | Set an app age rating | https://developer.apple.com/help/app-store-connect/manage-app-information/set-an-app-age-rating | 一部要約 |
| A8 | Age ratings values and definitions | https://developer.apple.com/help/app-store-connect/reference/app-information/age-ratings-values-and-definitions | 一部要約 |
| A9 | Overview of export compliance、Determine and upload app encryption documentation | https://developer.apple.com/help/app-store-connect/manage-app-information/overview-of-export-compliance | 一部要約 |
| A10 | Set a price | https://developer.apple.com/help/app-store-connect/manage-app-pricing/set-a-price | 一部要約 |
| A11 | Manage availability for your app on the App Store | https://developer.apple.com/help/app-store-connect/manage-your-apps-availability/manage-availability-for-your-app-on-the-app-store | 一部要約 |
| A12 | Sign and update agreements、Provide tax information、Enter banking information | https://developer.apple.com/help/app-store-connect/manage-agreements/sign-and-update-agreements | 一部要約 |
| A13 | Manage European Union Digital Services Act trader requirements | https://developer.apple.com/help/app-store-connect/manage-compliance-information/manage-european-union-digital-services-act-trader-requirements | 一部要約 |
| A14 | Overview for configuring In-App Purchases | https://developer.apple.com/help/app-store-connect/configure-in-app-purchase-settings/overview-for-configuring-in-app-purchases | 一部要約 |
| A15 | Offering account deletion in your app | https://developer.apple.com/support/offering-account-deletion-in-your-app/ | 全文 |
| A16 | Provide a custom license agreement | https://developer.apple.com/help/app-store-connect/manage-app-information/provide-a-custom-license-agreement | 一部要約 |
| AA | App Store Connect API のリファレンス（各オブジェクトの属性一覧。ページと同じ内容の JSON を読んだ） | https://developer.apple.com/documentation/appstoreconnectapi | 属性一覧を取得 |

### Google Play

| 記号 | ページ | source_url | 読み方 |
|---|---|---|---|
| G1 | Prepare your app for review | https://support.google.com/googleplay/android-developer/answer/9859455 | 本文 |
| G2 | Provide information for Google Play's Data safety section | https://support.google.com/googleplay/android-developer/answer/10787469 | 一部要約 |
| G3 | アカウント削除の要件 | https://support.google.com/googleplay/android-developer/answer/13327111 | 本文 |
| G4 | Manage target audience and app content settings | https://support.google.com/googleplay/android-developer/answer/9867159 | 本文 |
| G5 | Content ratings | https://support.google.com/googleplay/android-developer/answer/9859655 | 本文 |
| G6 | Permissions declaration form | https://support.google.com/googleplay/android-developer/answer/9214102 | 本文 |
| G7 | Sign-in details の要件 | https://support.google.com/googleplay/android-developer/answer/15748846 | 本文 |
| G8 | Create and set up your app | https://support.google.com/googleplay/android-developer/answer/9859152 | 本文 |
| G9 | Preview assets | https://support.google.com/googleplay/android-developer/answer/9866151 | 本文 |
| G10 | 翻訳と掲載言語 | https://support.google.com/googleplay/android-developer/answer/9844778 | 本文 |
| G11 | 無料か有料か、価格 | https://support.google.com/googleplay/android-developer/answer/6334373 | 本文 |
| G12 | 配信する国と地域 | https://support.google.com/googleplay/android-developer/answer/7550024 | 本文 |
| G13 | 開発者アカウントの確認と公開される情報 | https://support.google.com/googleplay/android-developer/answer/13634888 、 https://support.google.com/googleplay/android-developer/answer/10841920 | 本文 |
| G14 | 個人アカウントのテスト要件 | https://support.google.com/googleplay/android-developer/answer/14151465 | 本文 |
| G15 | Play App Signing | https://support.google.com/googleplay/android-developer/answer/9842756 | 本文 |
| G16 | アプリ内商品、定期購入 | https://support.google.com/googleplay/android-developer/answer/1153481 、 https://support.google.com/googleplay/android-developer/answer/140504 | 本文 |
| G17 | DSA のトレーダー申告 | https://support.google.com/googleplay/android-developer/answer/17594752 | 本文 |
| G18 | リリースの作成と公開、Managed publishing | https://support.google.com/googleplay/android-developer/answer/9859348 、 https://support.google.com/googleplay/android-developer/answer/9859654 | 本文 |
| G19 | Advertising ID | https://support.google.com/googleplay/android-developer/answer/6048248 | 本文 |
| GA | Google Play Developer API の REST リファレンス | https://developers.google.com/android-publisher/api-ref/rest | 目次と一部のリソース |

### 優先順位 10 で読んだ項目（F）

F は `data/store-submission-facts.json` です。項目ごとに、読んだページ、日付、事実を持ちます。前回「一部要約」だった A1、A4、A6 から A14、A16、G2 は、2026-12-07 に原文で読み直しました（上の表の「読み方」は最初の取得のときのものです）。

### 未確認（読めなかった、または読んだページに書かれていなかった）

| 項目 | 状況 |
|---|---|
| Apple Developer Program の加入審査の日数 | 記載なし（D-U-N-S の受け取り日数は確認） |
| Apple の App Review の Attachment のファイル形式 | 記載なし |
| Apple の App Privacy を設定する API | 目次を下位までたどって見当たらない。ないと明言した文はない |
| 公開中アプリの価格表や配信地域を API で送った場合の扱い | 記載なし |
| Play の既定の言語を後から変更できるか | 記載なし |
| Play の Data safety の CSV の質問 ID の全一覧と、API で送ったあとの提出状態 | 記載なし。サンプル CSV は開いていない |
| Play の組織アカウントのテスト要件と待ち時間 | 要件は個人アカウント向けと書かれ、組織の免除の明言はない |
| Play のカテゴリとタグが必須かどうか | 明言なし |
| Play の UGC と生成 AI の専用の申告 | 読んだページに記載なし |
| Play の一回限りの商品 ID の最大長 | 記載なし |

## 7. 優先して直す順番

「提出画面で初めて気づく」ことを減らす効果が大きく、ほかの修正の前提になるものから並べています。

1. **`start` の成果物に原稿フォルダと素材パックをつなぐ。** 版の設定に `metadata` と `pack` を入れ、原稿フォルダの雛形（言語ごとのファイル、`review_information/notes.txt`、申告票）を作る。今は `metadata` がないと Apple の公開方法・価格・年齢・暗号化・審査メモの反映が黙って何もしないので、これが残りすべての前提です。あわせて、何もしなかったときは理由を返すようにする。
   - 対応済み（2026-12-07）。`start --finish` が `listing/<platform>/<言語>/*.txt` と Apple の `review_information/notes.txt`、`pack/` を作り、版の設定がそれを指します。既にあるファイルは上書きしません。`draft` は設定しなかった項目と理由を `skipped` で返します。
   - 残り: 申告票（`apple_declarations.json`）の雛形は 2 で扱います。雛形の言語は既定の `ja` だけで、掲載する言語の質問は 4 で扱います。
2. **申告票を 1 枚にまとめ、`start` で聞く。** 広告、データ、年齢、暗号化、権利、アカウント作成、ログインの要否、UGC、AI を D に集め、`apple_declarations.json` との二重入力をなくす。`intake` を保存する前でも未回答を指摘する。ソースから下書きを出し、本人は確認するだけにする。
   - 対応済み（2026-12-07）。`start` が申告を 4 回（10 問）で聞き、プロファイルの `declarations` に保存します。版の確認リストには最初から入り、未回答は保存前でも `resume` が指摘します。Apple の年齢制限と暗号化は、当てはまる内容がない場合に申告の回答から作ります（属性の名前と型は出典 AA）。
   - 残り: ソースからの下書きはまだありません。当てはまる内容がある場合、利用者の投稿がある場合、子ども向けの場合の Apple の年齢制限は、今も `apple_declarations.json` に手で書きます。保存先は 2 章の D（原稿フォルダの 1 枚）ではなく、既存の回答と同じプロファイルにしました。App Privacy と Play 側の申告（Data safety、レーティング、対象年齢、広告）への反映は 6 と 7 で扱います。データの種類と用途、SDK の質問もまだありません。
3. **審査用ログイン情報の経路を作る。** 要否を D に、値を S（環境変数の名前か、パスワード管理の項目名）に置き、Apple は API、Play はブラウザで反映する。ログインが要るアプリでは、これがないと審査で止まります。審査連絡先も同じ経路にそろえ、`start` の連絡先の方針とつなぐ。
   - 対応済み（2026-12-07）。要否は申告の「審査での特別なアクセス」（`app_access`）です。値は環境変数 `LAUNCHTOWER_REVIEW_SIGNIN_NAME` と `LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD` から読み、どこにも保存しません。Apple は `review-signin <ID>` と `draft` が API で反映します（不要なら `demoAccountRequired` を false にするだけで、環境変数は要りません）。Play は書き込む API がないので、`review-signin` が App access の手順と出典（G7）を返し、ブラウザで入力します。審査連絡先も `draft` が同じ経路（`LAUNCHTOWER_REVIEW_CONTACT_*`）で反映し、渡されていない値は変数名つきで `skipped` に出ます。`start` の手順には、連絡先の方針が決まった時点と、ログインが要ると答えた時点で、この渡し方が出ます。
   - 残り: パスワードは送るだけで、読み戻して照合しません（API が返すかを確認していないため）。結果には `password: sent_not_read_back` と出ます。ユーザー名と要否は読み戻します。パスワード管理の項目名を保存する方式は入れていません（`op run` などの認証ランナーで環境変数に渡す前提です）。連絡先の氏名と電話は質問せず、環境変数で受け取るだけです。Play の Sign-in details の入力と読み戻しは自動化していません。Apple の添付ファイルは未確認のままです。
4. **掲載言語、アプリ名、ID の制約を外す。** 掲載する言語を聞いて `locales` に入れる。ストアに出す名前（日本語可）と内部の ID を分ける。Bundle ID とパッケージ名をストアごとに指定できるようにする。SKU を聞く。既定の言語は、Apple ではいつでも変更できると案内を直す。
   - 対応済み（2026-12-07）。アプリ名は日本語だけでも受け付けます（30 文字まで。App Store を選ぶと 2 文字以上）。内部の ID は、名前に英字があればそこから、なければ Bundle ID の末尾から作り、確認表に出します（2026-12-14 変更。数字だけでは「よるの1まい」が `1` になるため）。両方のストアを選ぶと、Android のパッケージ名を別に聞きます（同じなら `same`）。分けた場合、上の欄は Apple の規則だけで検査します。Apple を選ぶと SKU を聞きます（英数字・ハイフン・ピリオド・アンダースコア、先頭は英数字）。掲載する言語を聞き、既定の言語を先頭にして `locales` に入れ、原稿フォルダも言語ごとに作ります。Google Play の日本語は `ja-JP` として登録します（出典 G10）。既定の言語は、App Store Connect ではいつでも変更できると案内します。Apple の規則 4 件（名前の長さ、SKU、Bundle ID の変更、既定の言語）は A2 を原文で読み直し、`data/store-id-rules.json` に確認済みとして記録しました。
   - 残り: 内部の ID を自分で指定する質問はありません。言語コードの対応表は日本語と英語（米国）だけで、ほかの言語は書いたコードをそのまま両ストアに使います（ストアでコードが違う言語は、登録後にプロファイルの `locales` を直します）。Apple のロケールコードの一覧は公式ヘルプに載っておらず、API が受け取る `ja` と `en-US` を使っています。SKU の既定値の提案と、アプリの対応言語からの推定はまだありません。Play の既定の言語を後から変更できるかは未確認のままです。SKU と名前をストアへ入力するのはブラウザ操作です。
5. **Apple の反映に、足りない項目を足す。** アプリ名、サブタイトル、プライバシーポリシー URL、カテゴリ、著作権表示、第三者コンテンツの申告。どれも API に項目があり、今は送っていません。
   - 対応済み（2026-12-07）。本番の `draft` が、言語ごとの `name.txt`、`subtitle.txt`、`privacy_url.txt` をアプリ情報（`AppInfoLocalization`）へ送り、読み戻します。Apple 側にまだない掲載言語は追加します（名前が要ります）。カテゴリは `start` の最後の回「App Storeのカテゴリと著作権表示」で ID を聞き（主・副の 2 つまで）、反映するときに `/v1/appCategories` が返す一覧と照合してから送ります。第三者コンテンツの申告は、申告の `rights` から決めます（自作・該当なしは使わない、第三者の許諾ありは使う）。著作権表示は、聞いた権利者名に反映時の年を付けます。`apple_declarations.json` の `copyright` があればそちらが優先です。送らなかった項目は `skipped` に理由つきで出ます。属性とエンドポイントは出典 AA を 2026-12-07 に読んで確認しました。
   - 残り: カテゴリの ID の一覧は API のリファレンスに載っておらず、質問の時点では形式だけ検査します（一覧との照合は反映のとき）。README からのカテゴリの提案、サブカテゴリ（ゲームとステッカー）、tvOS のプライバシーポリシー本文、`privacyChoicesUrl` は扱っていません。既定の言語（`primaryLocale`）の変更は送りません。実際の App Store Connect への送信は試しておらず、検証はモックです。
6. **Play の反映に、足りない項目を足す。** 連絡先（メール、電話、サイト）、リリースノート、タブレットなどのスクリーンショット枠。Data safety は API の形式を確かめてから、API か CSV の取り込みかを決める。
   - 対応済み（2026-12-07）。連絡先は環境変数 `LAUNCHTOWER_PLAY_CONTACT_EMAIL`、`_PHONE`、`_WEBSITE` から読み、`edits.details` へ送って読み戻します（値は保存せず、結果には項目名だけを出します）。渡していない項目は変えずに `skipped` に出します。リリースノートは言語ごとの `release_notes.txt`（500 文字まで）をトラックの下書きに付けて読み戻します。タブレットは素材パックの `screenshots/google-play/tablet-7`、`tablet-10` を、プロファイルの `slots` で枚数を指定した場合に送ります（各辺 1080〜7680px、最大 8 枚）。Data safety は API の形式を確かめ（`safetyLabels` に CSV ファイルの中身）、API で送る方式にしました。`data-safety <ID>` が `data_safety.csv`（Play Console の書き出し形式）の形を検査し、`--send` を付けたときだけ送ります。出典は [edits.details](https://developers.google.com/android-publisher/api-ref/rest/v3/edits.details)、[edits.tracks](https://developers.google.com/android-publisher/api-ref/rest/v3/edits.tracks)、[AppImageType](https://developers.google.com/android-publisher/api-ref/rest/v3/AppImageType)、[applications.dataSafety](https://developers.google.com/android-publisher/api-ref/rest/v3/applications/dataSafety)、G2、G9、G18（2026-12-07 に読んで確認）。
   - 残り: `draft` が API で送るのは、`play_staging` を有効にしたテストトラックと、公開済みアプリの更新版です（初回の公開は今もブラウザ）。`draft` が作った編集は検証まで行い、commit しないので、ストアにはまだ反映されません。更新版は、本人の承認後に `submit` が審査へ送ります。Data safety の回答（CSV）は本人が Play Console から書き出して埋めます。申告の回答からの自動作成はありません。送ったあとは読み戻せないので、Play Console で確認します。折りたたみ、Chromebook、TV、Wear などの画像枠、掲載動画は扱っていません。実際の Play への送信は試しておらず、検証はモックです。
7. **API がない Play の申告を、D からブラウザ入力の台本にする。** レーティング質問票、対象年齢、広告、ログイン情報、カテゴリ、配信国、アカウント削除の URL。画面ごとに D のどの回答を入れるかを `docs/BROWSER-PROCEDURES.md` に書き、入力後に読み戻す。
   - 対応済み（2026-12-07）。`play-script <ID>` が、保存済みの回答から画面ごとの台本を返します（プライバシーポリシー、広告、ログイン情報、対象年齢、レーティング、Data safety とアカウント削除の URL、カテゴリ、配信国）。各画面に、メニューの場所、公式ページ、入力する値、本人が決めること、読み戻す内容が出ます。アカウント削除の URL は原稿フォルダの `account_deletion_url.txt` から読みます。手順は `docs/BROWSER-PROCEDURES.md` に追記しました。画面名は G1、G3、G4、G5、G12 と[カテゴリとタグ](https://support.google.com/googleplay/android-developer/answer/9859673)を 2026-12-07 に読んで確認しました。
   - 残り: レーティングの質問文と回答は公式ヘルプに載っていないため、画面で本人と確認します。対象年齢の年齢層（成人向け以外）、カテゴリは本人が選びます。読み戻した結果を Launch Tower に記録する機能はありません。実際の Play Console の画面では試していません。
8. **本人だけが行う手続きを、最初に一覧で見せる。** 契約、税、口座、支払いプロファイル、本人確認、DSA のトレーダー申告、Play の宣言への同意。有料か課金ありと答えた時点で、必要なものと所要の目安（確認できた範囲）を出す。
   - 対応済み（2026-12-07）。`start` の報告の `owner_steps` と手順の先頭に、本人だけが行う手続きを並べます（Apple の加入・最新の契約・DSA のトレーダー区分、Play の開発者アカウント・本人確認・トレーダー区分・Create app の宣言）。`start` は無料か有料かを両ストアで聞き、アプリ内課金の有無も聞きます。有料か課金ありと答えると、Paid Apps Agreement、税務と口座、お支払いプロファイルと口座の確認が加わります。課金の回答は本番の版の `purchases` に入ります。A10、A12、A13、G11、G13、G17 は 2026-12-07 に原文で読み直しました。
   - 残り: 所要日数は、公式ページに書かれていた D-U-N-S の無料発行の枠（30 日）以外は未確認です。新規の個人アカウントの端末の確認、Apple の加入の手順は読み直していません。手続きの完了状態は保存も確認もしません。既に登録したアプリには、この質問は出ません。
9. **有料の価格と課金商品。** 基準の国と価格、商品の一覧を聞き、反映の方法を決める。有料アプリと課金は件数が少ないので後ろに置きますが、質問だけは 2 と同時に入れます。
   - 対応済み（2026-12-07）。`start` は有料なら基準の国と価格を、課金ありなら商品の一覧（ID、種類、価格、定期購入の期間）を聞き、選んだストアの ID と期間の規則に合わないものを断ります。反映の方法は次のとおりです。Apple のアプリ価格は、価格が未設定のアプリに限り `draft` が API で設定して読み戻します（設定済みの価格は変えません）。Play のアプリ価格は `play-script`、課金商品は両ストアとも `product-script` の台本でブラウザ入力します。商品 ID は変更も再利用もできないため、API では作りません。表示名と説明は `listing/products/` の原稿に書きます。規則は Apple と Google のページを 2026-12-07 に読んで確認しました。
   - 残り: Apple の審査用スクリーンショットとレビューメモが必須か、Play の一回限りの商品 ID の最大長は未確認です。公開中アプリの価格表を API で作り直したときの反映のされ方も未確認のため、変更はしません。コードの Product ID との照合、商品の作成状況の記録はありません。実際のストアの画面と API では試していません。
10. **未確認の項目を読んで埋める。** 6 章の未確認の表を上から読み、確かめたものを `data/` の出典つきのファイルに移す。「一部要約」のページの必須・任意も、実装の前に原文で確かめ直す。
   - 対応済み（2026-12-07）。確かめた事実と残った疑問を `data/store-submission-facts.json` に移し、`scripts/validate.py` が出典と日付を検査します。分かったことのうち実装に影響するものを直しました。`play-script` に金融機能、健康アプリ、行政アプリの申告を追加し、課金商品の審査用スクリーンショットを必須と表示し、本人の手続きに Apple の D-U-N-S の日数と Play の端末の確認を追加しました。
   - 残り: 6 章の未確認の表の項目は、公式ページに記載がありません。申告の回答の質問（金融、健康、行政、ニュース、背景の位置情報、FGS）は `start` に足していないので、画面で本人と確認します。

1 から 3 までで、無料・ログインあり・課金なしのアプリは、提出画面での追加の確認がほぼなくなる見込みです。有料と課金ありのアプリは 9 まで要ります。

### 追加対応（2026-12-08）

- 端末の外に送るデータの種類（Apple と Play の大分類）、トラッキング、追加の申告が要る分野（金融、健康、行政、ニュース、背景の位置情報、FGS）を `start` と版の確認リストで聞きます。登録済みの版にも未回答として出ます。App Privacy への API 反映はなく、画面で入力します。分類は 2026-12-08 に[Apple](https://developer.apple.com/app-store/app-privacy-details/) と [Google](https://support.google.com/googleplay/android-developer/answer/10787469) のページで確認しました。
- `suggest-answers <ID>` がソースから根拠つきの下書きを出します。保存はせず、見つからないことを「なし」の根拠にしません。ヘルスアプリ申告の区分に当たりそうな語は、ファイルと行つきの候補（`health_candidates`）として返し、判定ではないと明示します。
- `play-account <アプリID>` が Play の開発者アカウントの種類（個人・組織）を保存し、金融・医療・VPN・行政の申告との突き合わせを出します（個人アカウントでは否認されるため、`intake`・`play-script`・`resume` が止めます）。
- 依存ライブラリから申告を拾います（2026-12-12）。`suggest-answers` と `start` が `dependencies` を、`resume` が `declaration_dependencies` を返し、ML Kit GenAI、広告SDK、Firebase、フォアグラウンドサービス権限などが効く申告と、提供元の公式ページに載るデータを示します。`play-script` はフォアグラウンドサービスの画面を追加します。規則は `data/dependency-declarations.json`（出典と読んだ日つき）にあります。
- `record-screen` が `play-script` の画面の入力済みを記録します。ストアからの読み戻しではありません。
- 残り: データの小分類と用途、子ども向けや投稿ありの場合の Apple の年齢制限（`apple_declarations.json` に手書き）、`product-script` の画面の記録。Play の本番は `draft` で送りません。送っても commit しない編集はストアに反映されず、commit は公開操作にあたるためです。
