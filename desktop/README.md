# Launch Tower Desktop

旧称は StoreGate です。CLI は `delivery/launchtower.py` で、環境変数は `LAUNCHTOWER_` で始まります。旧名の `delivery/storegate.py` と `STOREGATE_` の変数も、新しい名前が未設定のあいだは同じ意味で動きます。保存先は `~/Library/Application Support/LaunchTower` になりました（下の「保存先の移行」）。リポジトリの名前は、段階的に改名するまで `StoreGate` のままです。

案件の上部の発射台は、確認が取れた系統（機体・搭載物・管制・試験）からロケットが組み上がります。打ち上げの表示は、予定地域での公開を確認した版だけです。

Mac App Storeへの配信を、作業・確認結果・次の一手ごとに案内するmacOSアプリです。アプリ一覧から実際のアプリを追加するか、別枠の「訓練モード」で流れを試せます。画面の用語は[用語集](../docs/GLOSSARY.md)にまとめています。

ターミナルを使わずに入れるときは、配布しているディスクイメージ（`.dmg`）を使います。手順は[入れ方](INSTALL.md)にあります。

配布用のディスクイメージは `bash desktop/package.sh` で作ります（出力は `desktop/.dist/`、普段使いの `.build` には触れません）。署名と公証は、本人のキーチェーンにある証明書の名前を `LAUNCHTOWER_SIGN_IDENTITY` に、`xcrun notarytool store-credentials` で保存したプロファイル名を `LAUNCHTOWER_NOTARY_PROFILE` に入れたときだけ行います。未設定なら仮の署名で、受け取った人の Mac は初回に止めます（開き方は入れ方の手順にあります）。GitHubでリリースを公開すると、`.github/workflows/desktop-dmg.yml` が仮の署名のディスクイメージを作って、そのリリースに添付します。

自分でビルドするときは、macOS 14以降と、Swift 6・Python 3が使えるXcodeコマンドラインツールが必要です。リポジトリのルートから実行します。

```bash
bash desktop/build.sh
open "desktop/.build/Launch Tower.app"
bash desktop/build.sh --test
```

画面の動作確認では通常利用のLaunch Towerの起動状態、メモリ、空き容量を確認し、別のビルド先と保存先を用意します。テスト用の保存先に合成の案件を登録してから `desktop/run-ui-check.sh` を実行します。シェルが終了すると、起動したテスト用Launch Towerを終了し、起動前後のプロセスを照合します。

```bash
qa_dir=$(mktemp -d "${TMPDIR:-/private/tmp}/storegate-ui.XXXXXX")
mkdir -p "$qa_dir/workspace"
LAUNCHTOWER_DESKTOP_BUILD_DIR="$qa_dir/build" bash desktop/build.sh
bash desktop/run-ui-check.sh "$qa_dir/build/Launch Tower.app" "$qa_dir/workspace"
```

1. 「アプリを追加」でアプリ名・プロジェクトフォルダ・Bundle IDを登録します。フォルダはパスの貼り付け、Finderからのドラッグ、選択ダイアログで指定できます。存在しない場所は保存できません。「案件の基本情報を編集…」から名前・場所・Bundle IDを訂正できます。場所や識別情報の変更時は関連する確認をやり直します。続けて版、ビルド番号、地域、機能、公開方法を保存します。
2. 開発者アカウントの確認や待機理由を記録します。待機中に原稿、画像、審査メモなどを用意できます。
3. 「適用ルールと実機」でMacソース監査を実行します。macOSのSDK設定、権限の用途説明、HTTP接続先、ポリシー参照、Privacy Manifestを静的に検査します。ビルドスクリプトは実行しません。監査範囲外の署名資格・実機・申告は手動確認です。掲載情報を入力し、既存のLaunch Tower監査で確認します。指摘の項目へ戻って修正し、言語ごとに再検査します。掲載言語はApple対応一覧から選択し、追加した言語は原稿を確認して削除できます。主要掲載言語は配信設定で変更します。指摘の理由と直し方は日本語で表示し、詳細から原文を読めます。監査は入力した文面とURLの形式を検証します。ストアに実際に保存した文面・素材・申告、URLの到達性は別途照合します。
4. Xcodeの `.xcarchive` を、パスの貼り付け・ドラッグ・選択ダイアログで指定し、識別情報・署名の静的整合性・署名されたSandbox設定を照合します。配布用署名の資格、権限、実機動作、対象地域に適用される規制は、画面の案内に沿って確認します。
5. 公式画面で対象ビルドをアップロードし、処理完了、審査への提出、審査結果、配信地域ごとの公開を記録します。差し戻しの際は理由と影響範囲を選び、該当する工程を開き直します。

アプリ一覧には「このアプリは、審査に出せる状態ですか？」のカードがあります。審査に出してよい基準は[Go/No-Go基準](../docs/GO-NO-GO.md)で、同梱の `skills/launchtower-review/SKILL.md` をAIアシスタントに読み込ませると、その基準でGO・NO-GO・HOLDを答えます。カードの「スキルのファイルをFinderで表示」はファイルを示すだけで、何も実行せず、ストアへは何も送りません。

確認済みの工程は一覧から開いて点検記録を見返せます。従来のMac案件は、保存先の `delivery-workspace.json` に保存されます。保存先は `~/Library/Application Support/LaunchTower` です。改名前の `~/Library/Application Support/StoreGate` に記録があるあいだは、そちらをそのまま使います。読込に失敗した場合、再読込や、元ファイルを別名に保管してから直前のバックアップを復元できます。サンプルの保存先は別です。

保存が競合した場合は「保存を再試行」で別案件への変更を反映できます。同じ案件で競合した場合は「変更を控えに保存して読み直す」で未保存の内容を別のJSONファイルに残し、最新の案件を開けます。アップロード後に別のアーカイブを使う場合は、Xcodeでビルド番号を更新してから再照合します。

従来のMac案件画面では、App Store Connectで行ったアップロード・審査・公開の結果を本人が記録します。ローカルの検査結果と、本人による申告・実機・ストア照合を画面で区別します。

提出前には、ソース監査とアーカイブの保存済み結果が変わっていないことを再照合します。ソースの変更、基本情報の訂正、監査エンジンの更新に応じて再確認が必要です。古い保存データの掲載監査には一度再検査が必要です。審査中・公開済みの当時の確認履歴は、翌日や監査エンジン更新後も完了記録として保持します。

Macソース監査は `python3 scripts/macos-source-audit.py "/path/to/mac-app"` でも実行できます。既存ガードもmacOS専用の設定を検出するとこの監査へ振り分け、iOSとは別に報告します。複数プラットフォームの混在や容量上限、読取失敗は検査完了にしません。`.local`、`.build`、ビルド成果物、依存ライブラリとテストは対象外です。

対応する掲載言語とコードは、[Appleの対応言語一覧](https://developer.apple.com/help/app-store-connect/reference/app-information/app-store-localizations)と[公式ロケールコード表](https://developer.apple.com/documentation/appstoreconnectapi/managing-metadata-in-your-app-by-using-locale-shortcodes)を2026-11-21に確認しました。日本語の監査案内の正本は `desktop/Resources/Audit.xcstrings` です。

「適用ルールと実機」はソース監査・適用ルール・手動確認、「掲載情報と審査メモ」は掲載原稿・審査メモ・ストアとの照合を切り替えて使います。補助情報と保存済みの記録は見出しから開けます。[画面の情報整理と検証記録](INFORMATION-DESIGN.md)に比較結果と未確認の範囲を記載しています。

案件のない初回起動では、できること・対応ストア・アプリの追加の3ページを案内します。スキップで通常画面へ進めます。案件一覧の「使い方」から再表示と試し操作を選べます。進み具合は案件とは別の `onboarding-state.json` に保存します。[オンボーディングのページ地図と検証記録](ONBOARDING.md)を参照してください。

## 保存先の移行（StoreGate から LaunchTower へ）

保存先は `~/Library/Application Support/LaunchTower` で、バンドル ID は `io.github.taigashinohara.launchtower` です。改名前の保存先 `~/Library/Application Support/StoreGate` に記録（台帳・案件一覧・導入案内の状態）があり、新しい保存先に記録が無いあいだは、アプリもエンジンもそのまま旧保存先を使います。自動では移しません。

移すときは、Launch Tower を終了してから次を実行します。予行は何も書かず、移す件数、旧保存先を使っているプログラム、空き容量、台帳の中で書き換わる箇所の数を出します。

```bash
python3 delivery/launchtower.py migrate-workspace
python3 delivery/launchtower.py migrate-workspace --apply
```

`--apply` は、同じボリュームの作業フォルダへコピーし、全ファイルの中身と台帳の全行を旧保存先と突き合わせ、一致したときだけ1回の rename で新しい保存先を出します。台帳の中に入っている旧保存先の絶対パスは、コピーの側だけ新しい保存先のパスに書き換わります。確認記録の指紋は原稿の内容から作られるので、移しても「再確認が必要」にはなりません。途中で止まったときは作りかけを片付けるだけで、新しい保存先は現れず、旧保存先は1バイトも変わりません。旧保存先を消す操作はありません。新しい保存先で一覧と確認記録が前と同じことを確かめてから、利用者が消すかどうかを決めます。

訓練モードの記録（`StoreGate Prototype`）も `LaunchTower Prototype` へ移ります（`--skip-sample` で外せます）。設定は、新しいバンドル ID で初めて起動したときに、旧バンドル ID の設定から並べ替えと進行表示の2つだけを1回引き継ぎます。ウインドウの位置と大きさは引き継ぎません。バンドル ID が変わるため、macOS がフォルダへのアクセス許可をもう一度尋ねることがあります。

## 複数アプリの配信案件

起動後の「アプリ一覧」に、すべてのアプリが1つの一覧で並びます。「アプリを追加」で質問に答えて追加します。最初は登録に要る質問（ID・言語・無料か有料か・価格・アカウントなど8回）だけを聞き、配信する国・ポリシーの置き場所・連絡先・掲載文・テスター・申告・カテゴリは、登録した後に「詳細と操作」→「登録内容」の「あとで答える質問に答える…」から答えます（「残りの質問も今答える」で、登録の前に聞く進め方にもできます）。データの種類・申告の分野・掲載する言語・配信する国は印を付けて選び、課金商品は1行ずつ足します。一覧を読み込めないときは、空の発射台ではなく「アプリ一覧を読み込めません」と理由を出し、「読み込みを再試行」で読み直します。保存したデータは消しません。一覧は検索でき、状況順・名前順・バージョン順に切り替えられます。「自分で並べた順」ではドラッグか右クリックで移動します。設定ファイル（JSON）の読み込み、Mac専用の手順、サンプルは「その他」にあります。追加が終わると、その版を開いて点検とビルドを自動で始めます（ストアには接続しません）。案件の画面は、状態、次にすること（主なボタン1つと、まとめて進める「自動で進める」「ストアの下書きまで進める…」）、折りたたまれた「詳細と操作」の順に表示します。「詳細と操作」は、作業の一覧、テスト配信、ストアと端末の状態、ビルドと提出、登録内容、チェック結果、掲載画像の見出しに分かれます。iOSとGoogle Playの版では、掲載画像の見出しに 撮影 → 加工 → 目視 → 取り込み の4つの手順と、それぞれのコマンドの例（表示だけで、画面からは実行しません）を出します。どこから始めるかは素材パックの照合（`screenshots` のチェック）だけから読み、未着手なら撮影から、加工した画像の元が変わっていれば加工から、と示します。次の一手が掲載画像のときは、右の「現在地」の積み込みの下にも同じ4つを出します。テストの記録は次の1項目を表示し、ほかは折りたたみます。GUIとCLIは同じSQLiteを使います。保存先は既定で `~/Library/Application Support/StoreGate/delivery.sqlite3` です。検証時は `LAUNCHTOWER_WORKSPACE_DIR` で別フォルダを指定できます。従来のMac案件は初回表示で既存JSONの履歴を取り込み、元の案件画面は「Mac App Storeの従来の案件」から開けます。

アプリは呼ぶたびにPythonを起動せず、`delivery/launchtower.py worker` を保存先ごとに常駐させて使い回します（1行目が起動の合図、1つの要求に1行の応答）。要求を渡した後に応答が途切れたときは、提出や公開を二重に実行しないよう自動ではやり直さず、そう表示します。一覧を読み直して状態を確かめてから、必要なら実行し直してください。要求を渡せなかったと確かなとき（書き込めなかった、起動の合図が来なかった）だけ、別のワーカーか単発の起動で実行します。合図が来なかった後の60秒間は単発の起動で動きます。

Pythonは PATH から選ばず、Xcodeコマンドラインツールの `/usr/bin/python3` を `-E -s -B -u` で起動します。PYTHONPATH などのPythonの環境変数、`DYLD_*`、`BASH_ENV`・`ENV`、仮想環境の指定は渡しません。PATH、道具の場所（JAVA_HOMEなど）、`LAUNCHTOWER_*`、認証ランナーが渡す変数（`auth_env` に登録した名前など）はそのまま渡します。応答はコマンドごとの上限時間まで待ちます（ビルド・登録したテスト・撮影は配信エンジンの上限7200秒、ビルドのアップロードはTransporterの上限3600秒に、後始末の時間を足した長さ）。実行中は画面の「中止」で止められます。上限を過ぎた処理と中止した処理は止め、結果不明として表示します。ストアに書くコマンド（審査送信、公開、ビルドのアップロード、下書きの保存、審査の下書き、審査用ログイン・連絡先の保存、Data safetyの送信、自動でできる作業のまとめ実行）の結果が分からないときは、やり直さずに「審査と公開の状況を取得」かストアの管理画面で状況を照会してください。保存した承認で審査に送る・公開する操作は、アプリ名・バージョン・送信先を示す確認を1回挟みます。

一覧と状態の表示では、署名済み成果物の検査結果を、ファイルの属性・対象の設定・JDK・検査コードが変わらない間だけ24時間まで再利用します。提出や公開などを判断する検査は、毎回成果物を検査し直します。

初回は案件の「詳細と操作」の「始める前の確認」から、アプリ登録、認証、署名の設定、申告準備を確認します。CLIでは `preflight <ID>` です。読み取り権限を照合する場合だけ「ストアに接続して確認（読み取りのみ）」または `preflight <ID> --store` を選びます。管理画面で確認した登録・権限は「アカウント・権限」、申告案と担当者は「申告の準備」に記録できます。申告をストアで確定したあとに「担当者による申告」を記録します。 [Appleのアプリプライバシー](https://developer.apple.com/app-store/app-privacy-details/) · [Appleの輸出コンプライアンス](https://developer.apple.com/help/app-store-connect/manage-app-information/overview-of-export-compliance) · [Google Playのアプリのコンテンツ](https://support.google.com/googleplay/android-developer/answer/9859455)

新しい配信作業を始めるときは、対象にするプラットフォームを最初に確認します。複数を対象にする場合は、それぞれの版の配信設定を登録します。版の登録後に「開始時の確認リスト」を開くと、先頭に登録済みの対応プラットフォームが表示され、その後に配信条件・本人が決める申告・テスター・実機QAをまとめて確認できます。既存の版は「開始時の確認リストを記入」から開きます。登録済みの価格、地域、公開方法、初回扱い、課金、テスト計画を事前表示し、再登録で変わった項目には変更表示が出ます。保存した回答は同じ版の再開画面、配信条件、確認票で参照します。テスターの実アドレスや審査連絡先は既存の案件専用設定を使います。

保存すると、ローカルで未実施・再確認の配布設定、ソース、原稿を検査します。未定の申告が残っていても原稿と素材を準備できます。「端末なし」や「シミュレータのみ」は実機QAの待機理由として表示されます。画面と基本操作のシミュレータ証拠と、ストア入手・実機操作の証拠は個別に記録します。初回の本人確認・規約同意、審査送信、テスト配信開始、公開は各操作の対象版と影響を確認します。

配信地域に「全世界」を入力すると、ストアで利用できる全地域を配信する方針を記録します。`python3 delivery/launchtower.py defaults --regions worldwide` で、このワークスペースの新規本番案件の既定値にできます。版の設定で `regions` を省略すると既定値を使い、国コードを指定するとその版の設定を優先します。既定値は `defaults` で表示し、`defaults --regions unset` で解除できます。

全世界が選ばれた案件では、ストアで照合した対象地域を版の設定の `regions` に列挙し、`region_scope` に `worldwide` を指定して対象版を登録します。確認票に全世界の方針と地域一覧が表示されます。地域一覧の照合は本番の配信条件に含まれます。公開方式やテストトラックの地域は案件ごとに設定します。

ビルドが始められない、または失敗したときは、原因、待てば直るか、次の一手を画面に出します。コマンドの出力は、署名の値を伏せて保存先の `logs/` に残し、「ビルドのログをFinderで表示」で開けます。失敗の原因が確かめられないときは「不明」とします。

事前確認は、認証参照と実行環境への受け渡し、実際のAPI読み取り結果を表示します。照会が失敗した場合も、直近の成功日時と根拠を参照できます。案件の保存先・一時領域・ローカルビルドの作業領域と登録済み出力先の容量を確認します。ローカルビルドは対象領域それぞれに10 GiB、案件保存とCI案件の一時領域には事前確認の目安として256 MiBを表示します。端末の接続は診断時点の結果です。Androidは起動済みのローカルADBを照会します。端末IDや秘密値は事前確認の結果に含めません。

[プロファイルの例](../templates/delivery-profile.example.json)と[版の設定例](../templates/delivery-release.example.json)をローカルにコピーし、アプリに合わせて編集してください。設定内のパスは設定ファイルからの相対パスまたは絶対パスです。ビルドコマンド内のプロジェクト相対パスはリポジトリが基準です。ビルド、QA、再撮影のコマンドには、実行内容を確認したアプリの手順を登録してください。トークンや鍵は設定に入れず、`auth_env` に認証ランナーが発行する環境変数の名前を設定します。Google Playでは、その環境変数にサービスアカウント鍵のJSON（1Passwordから `op run` で渡す中身、またはファイルの場所）を渡すと、Launch Towerが実行のたびにメモリ上でアクセストークンを作ります。Play Consoleでサービスアカウントの権限は対象アプリと必要な操作に絞り、鍵は定期的に入れ替えてください。

```bash
python3 delivery/launchtower.py register /path/to/profile.json
python3 delivery/launchtower.py release /path/to/release.json
python3 delivery/launchtower.py prepare example/ios/1.0.0/1/production
python3 delivery/launchtower.py status example/ios/1.0.0/1/production
```

- `prepare` はポリシーガードと原稿の監査、素材・成果物の照合を実行します。IDの省略時は登録済みの各版を監査します。原稿は既存のmetadata-auditと同じディレクトリ形式です。撮影済みパックの画像は `07_submission/image-manifest.json` を使い、端末枠・言語・順序と実寸・形式・ハッシュを照合します。
- `build` はFlutterの登録済みコマンド、Xcodeのアーカイブと書き出し、またはGradleのRelease AABを実行します。Xcodeには `project`、`scheme`、`archive`、`export_options`、`export_path` が必要です。Androidには `bundletool` とアップロード証明書の `signer_sha256`、Appleには `team_id` が必要です。既存成果物は版の設定の `artifact` で登録できます。
- Androidの `check` と `prepare` は、アプリID・版・ビルド番号と署名が一致したAABの対象SDKを、選択した配信版の監査に使います。Gradleから読み取れないSDKの警告や、別のバリアントで検出した指摘も記録します。AABを差し替えた場合は、その版の監査を実行し直してください。
- Androidではプロファイルの `java_home` に、`bin/java`、`bin/jarsigner`、`bin/keytool` があるJDKのホームを指定できます。明示指定がなければ、実行できる `JAVA_HOME`、macOSがホスト向けに選んだJDK、`PATH` のJDKの順に調べます。既定の候補で起動できない場合は、次の候補を試します。事前確認と成果物の検査結果から、使用したJDKの場所、Javaの版、アーキテクチャを確認できます。アプリ固有のGradleやFlutter設定でJavaを上書きしている場合は、その設定も確認してください。
- Google Playの画像マニフェストには、電話のスクリーンショット2〜8枚、`02_images/promo/google-play/` の1024×500のRGBフィーチャーグラフィック1枚、`02_images/icon/google-play/` の512×512のRGBAアイコン1枚を言語ごとに含めます。画像はPNGで登録し、テストトラック編集では端末枠・アイコン・フィーチャーグラフィックをそれぞれ対応するPlayの画像種別へ割り当てます。
- 提出成果物は署名に加え、Appleの同梱Privacy Manifest、PlayのAABから得た対象SDKとデバッグ設定を検査します。iOSでパッケージ化時に空の `NSPrivacyAccessedAPITypes` を除去する場合、`privacy_manifest_sources` にリポジトリ内のソース相対パスをキー、アプリ内の同梱ファイル相対パスを値として指定できます。署名済みIPAで登録先になったファイルを検査し、該当する空項目の除去と他の内容の一致を確認した指摘に、IPAのハッシュを根拠として記録します。ポリシーガードも同じ登録を読み取り専用で参照し、登録済みで空項目のほかに問題のないファイルの指摘を、重大（critical）ではなく要確認（high）としてプロファイル名つきで報告します。登録は宣言であり、除去の確認は署名済みIPAの検査で行います。[AppleのTN3181](https://developer.apple.com/documentation/technotes/tn3181-debugging-invalid-privacy-manifest) · [Google Playの対象SDK要件](https://support.google.com/googleplay/android-developer/answer/11926878)
- CIのQA結果は `import-qa` または対象版のGUIメニューで取り込めます。JSONに `artifact_sha256`、テスト名の `suite`、根拠となる実行を識別する `run`、`pass` または `blocked` の `outcome` を入れます。実機・担当者による確認は、該当項目に別途記録します。
- Appleの版では、掲載画像の検査結果に `size_classes` が付きます。画像の寸法が、Appleの公式ページのどの画面サイズとして扱えるか（扱えないか）を、言語と枠ごとに報告します。寸法は `data/store-screenshot-sizes.json` にあり、載っていない寸法は推測せず拒否します。この報告は検査の合否を変えません。
- Appleの版（iOS・macOS）では、掲載画像の検査結果に `required_sizes` も付きます。Appleの公式ページが必須とする画面サイズ（iPhoneはDynamic Island（中型）、iPadに対応する場合は13インチ、MacアプリはMacの4種類のどれか）の画像が、既定の言語と、その端末の画像がある言語ごとに1枚以上あるかを、フォルダ名ではなく画像の寸法で判定し、足りなければ要対応にします。必須の区分は `data/store-screenshot-sizes.json` の `required` にあり、Apple TV・Apple Vision Pro・Apple Watch（すべての言語で同じ寸法）の判定も同じ関数にあります。資料が読めない・古い（180日超）・必須の区分が資料にないときは未確認とし、止めません。対象端末の回答と素材の食い違いは警告にとどめ、画像がまだない版は未着手のままです。
- `device-capture list` と `device-capture shot --device <端末ID> --out <フォルダ> [--app <バンドルID>] [--clean-status-bar]` は、すでに起動しているiOSシミュレータの画面を、PNG 1枚として撮ります（第1段階）。シミュレータの起動、アプリの起動・終了、インストール・削除・端末の消去は行いません。起動していなければ、そう伝えて止まります。呼び出しはすべて `/usr/bin/xcrun simctl` に引数のリストとタイムアウトを付けて渡し、シェルは通しません。使うサブコマンドは `list`・`io`・`status_bar`・`spawn` だけで、端末IDとアプリIDは、形を検査してから使います。`--clean-status-bar` は、撮影の間だけステータスバーを9:41・電波とバッテリー満タンにし、撮影後（撮影に失敗したときも）元に戻します。戻せなかったときは、手で戻すコマンドをメッセージに載せます。すでに上書きがあるときは、消すと元に戻せないため変更しません。画像は、指定したフォルダにだけ書きます（Launch Towerの作業領域・リポジトリ・素材パックの外。既存のファイルは上書きしません）。結果には、パス・容量・寸法・ハッシュと、その寸法がAppleのどの画面サイズとして扱えるか（`data/store-screenshot-sizes.json`）を載せます。何も保存・送信しません。実際のシミュレータでしか確かめられない項目は `docs/DEVICE-CAPTURE.md` にあり、そこに記録するまで未確認です。言語の切り替え、複数言語、Androidはこの段階には含みません。
- `device-capture shot --language <言語> --relaunch [--locale <ll_RR>] [--wait <秒>]` は、起動中のアプリをその言語で再起動して撮り、撮影後に言語の指定なしで起動し直します（第2段階）。アプリは起動中で、その言語を持っている必要があります。インストール済みアプリの `.lproj` フォルダと、Info.plist の `CFBundleLocalizations` に宣言された言語を先に読み、そのどちらにもなければ、何も変えずに止まります（宣言だけにある言語は撮り、結果にそう書きます）。アプリを終了して起動し直すのは `--relaunch` を付けたときだけで、`--app` と `--relaunch` のない `--language`、`--language` のない `--relaunch`・`--locale`・`--wait` は、呼び出し前に拒否します。起動引数は `-AppleLanguages (<言語>)` と `-AppleLocale <地域>` で、Apple公式の国際化ガイド（Xcodeのスキームエディタについて書かれたアーカイブ。2026-12-09に確認）が出典です。`simctl launch` 経由で今のシミュレータに効くかは未確認です。撮影に失敗したときや中断したときも、アプリとステータスバーを元に戻し、戻せなければ手で戻すコマンドをメッセージに載せます。撮れるのは再起動直後の画面で、変わるのはアプリの言語だけです（シミュレータ本体の言語は変えません）。`simctl` の呼び出しは、コードが作る形だけを通すようにしました（`launch` は `--terminate-running-process` と2つの言語引数だけ、`spawn` は `launchctl list` だけ、`get_app_container` はアプリ本体だけ）。第1段階では `spawn` の後ろに何でも渡せた部分も塞ぎます。許可するサブコマンドに `launch` と `get_app_container` を加えました。何も保存・送信しません。
- `device-capture shot` は、`--language` を複数回指定すると（最大10個）、言語ごとに「再起動 → 待つ → 撮る」を順に行い、1回の実行で全部撮ります（第3段階）。画像は `<出力先>/<言語>/01.png` に入り、最後にアプリを言語の指定なしで1回だけ起動し直します。ステータスバーは、最初に1回整え、最後に1回戻します。`--wait` は言語ごとの待ち時間です。最初の変更の前に、すべての言語を検査します（言語の形、綴り違いを含む重複、10個の上限、アプリがすべての言語を持っているか。足りない言語は、まとめて名前を挙げます）。出力先の中の言語フォルダがリンク・ファイル・99枚満杯のときは、素材パックへ書き込まれることのないよう、呼び出し前に拒否します。`--locale` は複数の言語では使えず、`ja-JP` のように地域まで書いた言語から、言語ごとに自動で作ります。途中の言語で失敗したときや中断したときも、アプリを1回だけ起動し直し、ステータスバーを戻します。撮れた画像は削除せずに残し、メッセージに言語と残した画像を載せます。結果は、複数の言語では `files` と `languages`、1つの言語（`--language` を1回だけ指定した場合を含む）では従来どおり `file` と `language` です。言語が違うのに同じ画像になったもの（言語の指定が効かなかったときの形）、同じ言語フォルダから表示される言語、言語ごとに画像の寸法が違うことを、注意として結果に載せます。`simctl` の呼び出しの形もサブコマンドも増えていません。実際のシミュレータでの動作は未確認です（`docs/DEVICE-CAPTURE.md`）。何も保存・送信しません。
- `device-capture import <対象版のID> --from <撮影のフォルダ> [--locale <言語>] [--locale-map <言語フォルダ=言語コード>] [--slot <枠>] [--pick <番号>…]` は、`shot` で撮った画像を、登録済みのiOSの対象版の素材パックと画像マニフェストへ取り込みます（第4段階）。素材パックと掲載言語は、登録済みのものを使います。`--reviewed` なしの実行は読み取りだけで、何も書かず、各画像の元のパスとハッシュ・寸法とAppleの画面サイズ・入れる枠と言語と順序・書き出すファイル・アルファチャンネルを外すか、を計画として表示します。画像の中身（撮りたい画面か、空白や起動画面でないか、個人情報が写っていないか）は判定しません。自分で開いて確かめた後に、計画の確認値を `--reviewed` に付けて実行したときだけ書きます。確認値は、元の画像のハッシュ・書き出すファイル・素材パック・対象版から作るため、確認後に画像や素材パックが変わると合わず、何も書きません。書くのはコピーだけです。撮影フォルダは変えず、素材パックの既存のファイルは上書きせず（排他的に作成し、使用済みの名前と順序は飛ばします。1つの言語・枠に10枚まで）、`02_images/screenshots/apple/<枠>/<言語>/shot-NN.png` と、`07_submission/image-manifest.json` の項目（`locale`・`order` つき）を足します。元のマニフェストは `image-manifest.json.<ハッシュ12桁>.bak` として隣に残し、読み込めないマニフェストと、素材パック内のリンクは、辿らず拒否します。書いた後に既存の検査（`inspect_images`）を通し、取り込んだ画像が計画どおりに受理されなければ、すべて元に戻します（中断したときも）。結果には、素材パックの検査の問題、`size_classes`、`required_sizes` を情報として載せます。寸法はAppleの公式ページに載っているものだけを受け付け、丸め・拡縮・推測はしません（近い公式サイズは案内します）。入れる枠は寸法から決め（Dynamic Islandの大型は `iphone`、中型は `iphone-medium`、iPadは `ipad`。これはLaunch Towerの取り決めで、Appleの値ではありません）、決められない寸法は `--slot` で指定したときだけ取り込みます。言語フォルダは `data/store-locales.json` で対象版の言語へ対応づけ（`ja-JP`→`ja`）、表にない言語（`fr` など）は `--locale-map fr=fr-FR` と指定したときだけ取り込みます。シミュレータの画像は全画素が不透明なRGBAで、Appleは画像にアルファチャンネルや透明を含められないとしている（2026-12-09に確認）ため、全画素が不透明なときだけ、色はそのままでアルファチャンネルだけを外した複製を置きます。透明・半透明の画素が1つでもあれば拒否し、背景は作りません。実機（iPhone 18 Pro Max）の画像で、取り込みと検査の受理、色の一致（3,785,760画素）を確認しました（`docs/DEVICE-CAPTURE.md`）。ストアへは何も送りません。
- `device-capture shot --language ... --relaunch --open-url <リンク> [--open-wait <秒>]` は、言語ごとの再起動の後にリンクを開いてから撮るので、アプリの深い画面を、その場にいなくても全部の言語で撮れます（第5段階）。リンクは、インストール済みのアプリが自分のInfo.plist（`CFBundleURLTypes`）に宣言した独自スキームのものだけです。`http`・`https`・`file` などは、誰が宣言していても開きません。宣言のないスキームは、宣言されているスキームを示して止めます。`--language` が必要で、1回の実行に1つです。リンクの「?」と「#」以降は結果に出しません。リンクで画面が開いたか、アプリが前面にあるかは確認しません（結果の注記にそう書きます）。リンクを開くのはアプリの中で操作を1回行うのと同じで、データを変えるリンクは元に戻せません。画面を見せるだけのリンクを選んでください。
- `pages-draft <ID> --out <書き出すフォルダ>` は、保存済みの申告から、プライバシーポリシーとサポートページの下書きを、静的なHTML（日本語・英語。言語は対象のロケールに従い、それ以外の言語は出しません）で書き出します。文は `data/policy-sentences.json` の固定文で、申告の回答（データの扱い・送るデータの種類・広告・トラッキング・アカウント作成・対象年齢・課金・生成AI・投稿）と、掲載原稿フォルダの `listing/policy/answers.json` の回答（提供者名・利用サービス名・利用目的・依頼の受付・削除までの日数）だけで選びます。AIは文を書かず、回答のない文は出ません。未回答の申告があると、何が未回答かを示して止まり、「なし」とは扱いません。回答どうしが食い違うときも止まります。断定する語や法令の引用は、固定文にも書き出したページにも入りません。削除までの日数は、日数と「依頼を受け付ける」の両方を答えたときだけ書きます。書き出したページには下書きの帯と印が付きます。内容を読んで承認したら `--approved` を付けて出し直すと外れます。結果の `gaps` には、回答にないためページに書いていない、AppleとGoogleの公式ページが求める項目（利用目的、サービス名など）を載せます。これは法的助言ではありません。サポート用のメールアドレスは、引数ではなく環境変数 `LAUNCHTOWER_PAGES_CONTACT_EMAIL` で渡します。HTMLにだけ書き、登録情報・結果・ログ・承認票には書きません。書き出し先は新規か空のフォルダで、Launch Towerの作業領域とリポジトリの外に限ります。上書きせず、通信もしません。公開は本人が行います（`pages-connect` を参照）。
- `creative-check <素材パックのフォルダ>` は、`02_images/creative/header`・`search`・`universal` に置かれたApp Storeのヘッダー、検索アート、共通の1枚を、拡張子・寸法・縦横比・アルファチャンネルについて `data/store-creative-assets.json`（Appleの公式ページを確認した値）と照合します。3つとも任意なので、置かれていないことは問題にしません。ヘッダーと共通の1枚はPNGのみ・寸法は完全一致です。安全領域（文字やロゴが切れないか）は目で確認する案内として出すだけで、判定しません。端末ごとの切れ方はAppleが公開していないため扱いません。読み取りだけで、何も保存・送信しません。
- `preview-check <ファイルまたはフォルダ>` はApp Preview動画のヘッダーを読み、拡張子・容量・長さ・解像度・映像コーデックと、音声トラックのコーデック・サンプルレート・ステレオの組み方を `data/store-app-preview-specs.json` と照合します。音声トラックが無い動画と、有効になっていないトラックは、警告として示すだけで合否を変えません（Appleのページは音声をステレオと定めていますが、音声の無い動画を受け付けるかは書いていないため）。`--kind` に `iphone`、`ipad`、`mac`、`tv`、`vision` のいずれかを渡すと、その種類の解像度だけを受け付けます。読み取りだけで、何も保存・送信しません。ヘッダーを読めないファイルは合格にせず「読み取れない」と返します。端末の枠で囲んでいないかなどの見た目は、目で確認してください。
- `published-check --store-id <数字のアプリID> --country <国コード>` は、`update` に手入力する公開中の版とBundle IDを、Appleの公開情報と照合します。`--published-version` と `--bundle` を渡すと照合し、食い違いを警告します。通信するのはこのコマンドを実行したときだけで、読み取りだけです。何も保存せず、手入力の値も書き換えません。URLとアプリ名は受け取りません。結果は参考です。公開情報は国で違い、新しい版の反映が遅れることがあります。Appleの資料に載っているのはIDによる問い合わせだけで、版の項目は載っていません（`data/store-lookup-facts.json`）。Google Playには同等の公開の窓口がないため対象外です。
- `draft` はAppleの編集可能な版に画像と原稿を配置し、読み戻します。プロファイルの `placement_groups` に、画像の端末枠とAppleの現行Asset Libraryの配置グループの対応を指定します。Appleのアプリ登録と版・掲載言語の作成はApp Store Connectで行います。
- Appleの `upload-build` は書き出したIPA・PKGをTransporterで投入し、処理後の再実行で対象ビルドの紐づけと読み戻しを行います。プロファイルにチームの `issuer_id`、`transporter_key_id`、プロバイダの短縮名を設定し、既存の認証ランナーから利用します。Google Playは対象トラックのversionCodeを照会します。テストトラックに限り、書き込み権限を確認してプロファイルで `play_staging` を有効にすると、編集中のAAB・画像・掲載情報を検証できます。編集を確定する場合は、Play Consoleで審査・公開への影響を確認してください。本番案件の `draft` は監査済みのローカル原稿と素材を表示するため、ストア認証前にも利用できます。
- `submit` と `publish` は操作の確認内容をJSONで返します。Appleで実行する場合は最新の内容を確認し、`--approve` に返された確認値を渡します。確認値は対象版の成果物・掲載内容・配信条件・ストアの状態に紐づきます。Appleで承認後自動公開を選択した版は、案件とストア設定が一致した場合に限り、審査送信の確認値に自動公開の影響を含めます。Google PlayはPublishing overviewで審査と公開を操作し、`store-status` で照会します。案件の `internal` はGoogle Play APIの内部テストトラック `qa` として照会します。[Google Playのトラック名](https://developers.google.com/android-publisher/tracks)
- Appleの公開後は、対象版の「App Storeで公開されたか確認」または `verify-publication <ID>` で、App Store Connectの配信状態とビルド番号、予定地域ごとの公開カタログの版とURLを確認します。すべての予定地域で版が一致すると、公開確認を案件に記録します。[Appleの公開カタログ取得](https://developer.apple.com/library/archive/documentation/AudioVideo/Conceptual/iTuneSearchAPI/LookupExamples.html)
- Google PlayやAppleの地域別照会で手動確認が必要な場合は、各地域から対象版を入手できることを確認し、GUIの「公開後の入手確認」または `attest <ID> publication --region JP --note <確認根拠>` で記録します。複数の地域には `--region` を繰り返して指定します。記録時にストアAPIから対象ビルドの配信状態も確認します。

### Appleの審査連絡先

名・姓・電話番号・メールは、リポジトリの外にある案件専用の `.env` から渡します。たとえば `~/.config/launchtower/<アプリID>/.env` を用意し、ファイルの権限を `0600` にします。1Passwordで管理している連絡先は `op://` の参照を使えます。公開マニュアル、チャット、Git、案件の確認票には変数名だけを記録します。

```dotenv
LAUNCHTOWER_REVIEW_CONTACT_FIRST_NAME=""
LAUNCHTOWER_REVIEW_CONTACT_LAST_NAME=""
LAUNCHTOWER_REVIEW_CONTACT_PHONE=""
LAUNCHTOWER_REVIEW_CONTACT_EMAIL=""
```

電話番号は `+` と国番号から始め、数字を続けます。Launch TowerのAppleターゲットに `auth_env` を登録し、承認済みの認証ランナーから対応するApp Store Connect APIトークンを渡します。対象の版とビルドを指定して次を実行します。

```sh
op run --env-file="$HOME/.config/launchtower/<アプリID>/.env" -- \
  python3 delivery/launchtower.py review-contact '<対象版ID>'
```

対象のApp Storeアプリ・版・有効なビルドと編集可能な下書きを照合してから、審査連絡先を保存します。保存結果を読み戻せた場合は `review_contact_verified` が返ります。値はCLI出力や案件DBに記録されません。審査への送信と公開は、それぞれ対象版の確認を経て実行します。[Appleの審査連絡先](https://developer.apple.com/documentation/appstoreconnectapi/app-store-review-details)

### テスト配信と実機QA

対象版を選ぶと、iOSではTestFlight、Androidでは登録したテストトラックの記録欄が表示されます。ストア管理画面で対象ビルドのテスト配信を確認し、テスターの参加、端末での入手可否、インストールをそれぞれ記録します。配布ページが開かなかった場合は「要確認」で根拠を保存し、再試行の結果を同じ端末名で記録します。前回の結果は「過去のテスト記録」から確認できます。

Google Playの参加リンクは対象トラックのPlay Consoleからコピーします。「端末向け案内をコピー」で、アプリ名・版・ビルド番号と参加手順をまとめてメールなどに貼り付けられます。TestFlightの内部テスターにはApp Store Connectから招待します。外部テストで公開招待リンクを発行済みの場合は、Launch Towerにも登録できます。 [Google Playのテスト案内](https://support.google.com/googleplay/android-developer/answer/9845334) · [TestFlightの内部テスト案内](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers/)

インストール時に端末名・OS・確認できた版とビルド番号を記録します。ビルド番号の根拠には端末での照合、テスター報告、ストア管理画面を指定できます。分からない項目は空欄にできます。実機QAは、インストールできた端末を選んで「PDFを取り込む」など操作ごとに記録します。新しいインストール結果を保存した場合、以前の実機QAは履歴から確認できます。提出前チェックの「対象版の実機確認」は、本番向けの確認が済んだ時点で保存します。

CLIはGUIと同じ記録を読み書きします。以下はGoogle Playの内部テスト案件での例です。

~~~bash
release_id=example/android/1.0.0/1/internal
python3 delivery/launchtower.py test-link "$release_id" --url https://play.google.com/apps/testing/org.example.app
python3 delivery/launchtower.py record-test "$release_id" availability --device 'テスト端末' --source tester --outcome blocked --note '参加済み。配布ページでアイテムが見つからない'
python3 delivery/launchtower.py record-test "$release_id" installation --device 'テスト端末' --os 'Android 16' --version 1.0.0 --build 1 --build-source store --source tester --outcome pass --note 'Playの配布ページから入手。端末で版を確認'
python3 delivery/launchtower.py record-test "$release_id" qa --device 'テスト端末' --operation 'PDFを取り込む' --source tester --outcome pass --note '合成PDFを追加し、ライブラリから開けた'
python3 delivery/launchtower.py test-status "$release_id"
~~~

### 配信作業の再開と確認票

案件を開くと、選択中の工程の担当、止まっている理由、再開条件が上に出ます。iOSではテスト配信と本番配信を切り替えられます。テストの計画は配信設定の `test_plan` に端末名と操作名の配列で登録します。指定端末で対象版とビルドを照合し、計画した操作の結果と保留した追加QAの理由を記録します。

~~~bash
python3 delivery/launchtower.py intake "$release_id"
python3 delivery/launchtower.py intake "$release_id" --answers-json '{"price":"free","regions":"JP","ipad":"none"}'
python3 delivery/launchtower.py resume
python3 delivery/launchtower.py resume "$release_id" --phase test --prepare --store
python3 delivery/launchtower.py resume "$release_id" --phase test --device 'テスト端末' --device-id '<端末ID>'
python3 delivery/launchtower.py approval-packet example/ios/1.0.0/1/production --action submit
~~~

- `intake` の回答は項目の `key` と選択肢の `value` を使います。未定は `pending`、表示された項目の該当なしは `na` です。テスト計画は「端末名: 操作, 操作」を改行で区切ります。編集競合を検出するには、取得した `revision` を `--revision` で渡します。
- アプリ一覧の上にある「アプリを追加」は、最初にアプリのソースのフォルダを選びます（必須）。フォルダから読み取った推奨値（対象ストア、アプリ名、識別子、版、言語、申告の一部）を根拠のファイルつきで一覧にし、直したい行だけ「変更」して「この内容で進める」と保存します。残りの質問（アカウント、公開ページなど）を少しずつ聞き、途中で閉じても続きから再開できます。内部では `launchtower.py start` を呼び、登録はこの Mac だけに行い、続けて `go <アプリID>` で点検とビルドを始めます。ストアには何も送りません。URL・メール・鍵は入力しません。
- 案件の詳細にある「ストア側のIDを登録…」は、ストアでアプリを作った後に分かるID（Apple ID、チームID、Play ConsoleのIDなど）の不足項目と確認場所を表示し、入力したIDだけを `launchtower.py store-ids` で登録します。鍵・パスワード・認証用ファイルの中身は入力せず、登録済みのIDは変更できません。
- 複数ストアを対象にする場合は、本人が確認した版のIDだけを `kickoff` にまとめて渡します。`platforms` に対象、各版の `open_questions` に未解決・変更された質問が表示されます。登録済みの回答や読み取れた事実は `intake` と `store_conditions` で参照します。`--store` は読み取りを許可された場合にだけ追加します。
- `resume` の手順には、対象のアプリ・版・ビルド・トラック、実行担当、影響、再開条件が含まれます。Play APIの編集検証、Play Consoleのレビューでの下書き保存、テスト配信開始はそれぞれ公式画面での効果を照合します。Appleの審査用下書きへの追加は下書きの照合として扱います。
- `resume` のJSONには工程別の `steps`、着手できる `runnable`、実行した確認の `progress` が出ます。IDを省くと登録済みの全案件を照合します。`--prepare` は未確認または再確認になったソース・掲載原稿の監査と、登録済みのアプリ固有の配布設定の検査を進めます。登録されたビルドやアプリ固有のコマンドは、それぞれの操作から実行します。照会できない項目があっても、後続の確認や他の案件へ進みます。
- `--store` は指定の工程・ビルドを読み取り照会します。端末照合は指定した端末で対象アプリの版とビルドを読み取り、確認元と時刻を保存します。参加・入手経路・操作結果の記録はテスト工程で確認します。端末IDは実行時の指定に使い、保存する履歴には端末名を使います。 [TestFlightのビルド状態](https://developer.apple.com/documentation/appstoreconnectapi/internalbetastate) · [Playのトラック配信API](https://developers.google.com/android-publisher/api-ref/rest/v3/applications.tracks.releases)
- 本番の確認票には対象版、配信条件、ローカル原稿、掲載画像の順序とハッシュ、申告・QA、ストアの読み取り結果が表示されます。Google Playでは同じアプリ・版・ビルドのテストトラックの記録も表示します。「比較基準を保存」または `--baseline` で記録した内容と次回との差分を表示します。審査送信と本番公開は、対象版と操作内容を確認して個別に承認します。確認票の「審査送信の承認へ…」を押すと、ストアの今の状態と照合し、送る内容を見て承認する画面が開きます。ここまでは何も送りません。
- 「自動で進める」は `go <アプリID>` を実行し、そのアプリの進行中の全バージョンで点検とビルドを続け、残りを担当ごとに示します。アプリのフォルダに掲載文・審査メモ・ポリシーのURLがあれば、空の原稿にそのまま写します。iOS・macOSのアプリでは、ビルドの前にXcodeのサインイン、必要な証明書、App Store配布用プロファイルを確かめ、足りないものを説明と手順つきで本人の作業の先頭に出します。別のビルドの実行中やメモリ不足のときは、最大10分待ってからビルドします。「ストアの下書きまで進める…」は `--to-store` を付けて、ビルドのアップロードと下書きの保存まで進めます。保存した承認か事前承認があるバージョンは審査にも送るので、押した後に確認を挟みます。公開はしません。
- 「シンプル表示」は、アプリのアイコン、いまの状態の短い言葉（自動の作業中は回る輪と「〜中」）、次の操作1つだけの画面です。ボタンは「次にすること」と同じもので、承認・質問・記録は今までと同じシートが開きます。「アプリ一覧」で一覧を出し、「詳細」で今までの画面に戻ります。初期値は今までの画面で、選んだ表示を覚えます。点検の指摘を直す、紹介文や掲載画像を用意するといった作業では、「頼む文面をコピー」でAIアシスタントに貼る文面をコピーできます（自分でやる場合はフォルダを開くボタン）。終わったら「〜ができた」を押すと、点検とビルドをやり直します。ストアには何も送りません。
- ストアの処理や審査を待っている版では、「30分ごとに状態を読み取り、変わったら通知する」を選べます（既定はオフ）。アプリを開いている間だけ動き、読み取りだけを行います。
- ストアの認証は、アプリを起動した環境の変数から読みます。Finderから開いた場合は渡らないため、ストアの作業は認証待ちになります。

macOSでGUIの回帰確認を実行する場合は `bash desktop/check-delivery-ui.sh` を使います。合成案件で参加案内のコピー、入手不可からの再試行、QAの再記録、確認票の比較基準の保存を操作し、CLIで読み戻します。確認票から承認の画面へ進むまで何も送らないこと、アプリを登録するとその版に移って自動の作業が始まることも確かめます（`go` と `submit` の応答は合成）。シンプル表示は、今までの画面からの切り替え、一覧の開閉、別のバージョンの選択、「詳細」で戻ること、選んだ表示を覚えていること、頼む文面がコピーされて「〜ができた」で点検のやり直しだけが呼ばれることを確かめます。右の「現在地」パネルは `Tests/Fixtures/journey-*.json` の架空の段階を重ねて、段階の表示と移動、次の一手がパネルに出ないこと、次の一手が掲載画像のときだけ掲載画像の手順が出て押すと中央の手順へ移ること、実行中の表示、開閉を確かめます。ビルド先を別ボリュームにする場合は `LAUNCHTOWER_UI_BUILD_ROOT` にそのフォルダを指定できます。

### 配信条件・承認と判断の引継ぎ

- 事前確認では、契約・アカウント、地域、申告、Play製品版アクセスの確認元と取得日時を表示します。Appleの読み取り照会はアプリに設定された地域をストア地域IDのまま取得し、対象版の配信予定や公開済み地域とは区別します。[App Store Connectの地域取得](https://developer.apple.com/documentation/appstoreconnectapi/get-v2-appavailabilities-_id_-territoryavailabilities) 読み取りAPIで取得できない項目は、許可済みの管理画面で対象アカウント・アプリ・版・トラックを照合して `record-store-conditions` で記録します。Playの地域取得APIには編集IDが必要なため、読み取り照会は編集を新規作成しません。[Playの地域取得](https://developers.google.com/android-publisher/api-ref/rest/v3/edits.countryavailability/get) 取得できなければ `unknown` を記録します。直近の確認値と再取得できなかった日時を保持し、確認票では前回の値だと明示します。
- Play Consoleの記録には、アプリの管理画面URLから確認した数字の文字列 `play_console_developer_id` と `play_console_app_id` をAndroidプロファイルに登録します。API用の `store_id`（パッケージ名）とは別です。別アカウント・別アプリのURLでは記録できません。初めて両IDを登録する場合や登録先を変更した場合は、対象版の配信設定を再登録してから進めます。既存の根拠は削除しませんが、異なる登録先に引き継ぎません。
- Google Playの初回本番案件は、アクセス付与済みか申請不要を確認するまで照合待ちです。参加人数や日数は対象アプリのPlay Consoleのダッシュボードで確認し、テスト実績からアクセス付与を推測しません。地域と申告は対象版・トラックごとに記録でき、記録した地域が本番の配信予定と異なる場合は差分を表示して提出を止めます。[Playのクローズドテスト要件](https://support.google.com/googleplay/android-developer/answer/14151465)
- 同じ版を再登録すると、設定で省略した回答は保持します。別の版へ既存方針を適用する本人の意思が確認済みなら、`intake` の `--reuse-from` と `--reuse` で項目を明示します。新しい版でも有効と確認した価格、地域方針、公開方式、対象端末などを選びます。全世界の実際の地域一覧、版ごとの申告、テスター宛先、審査送信・公開の承認は対象の記録を照合します。
- `resume <ID> --run` は、待機中にも利用できる監査、登録済みQA、Playのローカル原稿表示用の確認を進めます。中断した監査は `--prepare` で再試行できます。対象を一件指定した `--run --store --apply-drafts` は、読み取りに加え、対象版で許可したAppleの下書き更新やPlayの未確定編集を読み戻すところまで進めます。成果物がない場合のローカルビルドは `--build-missing`、Appleへのビルド投入・照合は `--upload-build` で対象版を明示します。Playの編集の確定、申告の確定、テスト配信開始、審査送信、公開、連絡先への案内送信にはそれぞれの操作の承認を使います。
- `submit` または `publish` の確認値に対して `--save-approval <確認値>` を指定すると対象版と操作の承認を記録します。後で同じ条件で進む場合は `--use-approval` で再照合します。影響する設定・証拠・ストア状態が変わると、変更前後を表示して承認待ちに戻ります。Appleの送信結果が不明なときは、本番工程の `resume` に `--store` を追加して照合します。同じアプリ・ストア上の版・ビルドで受付を確認できた場合だけ記録を更新します。受付確認後にストア表示が戻った場合も保存済み承認で再送せず、対象版と操作履歴の管理画面での照合を案内します。
- 対象版の基本動作、適用される審査・法令要件、検出した実際の問題は提出前に確認します。テスト計画に追加QAを登録しただけでは本番の提出条件は増えません。既存の `qa_command` は従来どおり必須です。そのコマンドを補足確認とする判断が済んでいる場合は `qa_required: false` を明示します。未実施の追加操作に対する本人の判断は `defer-test-qa` で、対象の成果物、端末、操作、残るリスクに紐づけて記録します。対象ビルドで観測した重大・高の問題は、同じ操作の成功を対象版で確認するまで本番でも要対応です。
- QAコマンドの起動失敗・タイムアウト・終了コードだけでは、アプリの問題とは判定しません。未検証のリスクとして保存し、環境や登録済み手順を確認後に `qa` または `resume` の `--prepare --run` で明示的に再試行します。必須QAの未確認や、記録済みの実際の不具合は引き続き提出前に対応します。
- 掲載原稿の監査は重大・高の指摘を通過扱いにしません。URLをTLSやネットワークの都合で確認できないときは、リンク切れと断定せず未検証とします。接続環境を確認してから `resume <ID> --prepare` で掲載原稿を再検査してください。
- ソース監査で個別の指摘を確認したときは、画面の「この指摘を確認」または `review-finding` に対象の確認値、判断、理由、根拠の参照先を指定します。判断はストア、版、署名済み成果物、ソース監査、配信条件に紐づきます。例えば対象機能が無効なら、署名済み対象版の挙動やビルド設定で裏付けます。確認条件が変わった指摘は再評価します。
- ストアの配信版、端末のインストール情報、起動中アプリの画面に表示された版は別の照合結果です。表示された状態は `record-readback` で確認元とともに保存できます。不一致が見つかった端末の旧QAは履歴に残し、対象ビルドに揃った後の操作だけを新しい結果として扱います。端末での入手可否は「ストアの反映待ち」にして、対象アカウントから参加リンクを開き直した結果を追記できます。確認済みの宛先へのメールは、対象ビルド番号を含む案内をコピーし、送信承認に従います。

~~~bash
python3 delivery/launchtower.py kickoff "$ios_release_id" "$android_release_id" --store
python3 delivery/launchtower.py record-store-conditions "$release_id" \
  --source https://play.google.com/console/developers/123/app/456/app-dashboard \
  --values-json '{"production_access":"closed_test_required","minimum_testers":12,"minimum_days":14,"opted_in_testers":0}'
python3 delivery/launchtower.py intake "$release_id" --reuse-from '<同一ストア・トラックの過去版ID>' --reuse price --reuse publication
python3 delivery/launchtower.py record-readback "$release_id" running_app --device 'テスト端末' --version 1.0.0 --build 1 --note '設定画面のバージョン表示'
python3 delivery/launchtower.py defer-test-qa "$release_id" --device 'タブレット' --operation '最大文字サイズでの閲覧' --note '本人が初回配信後の追加確認を選択。実機の最大文字サイズでの表示は未確認'
~~~
