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

1. [開発者ダッシュボード](https://chrome.google.com/webstore/devconsole)で投稿者のアイテム一覧を開き、対象投稿者とアイテムの ID を表示されたURLから取得する。アカウント番号 `/u/N/` は選択中のブラウザから取得する。登録画面や本人確認が出たときは本人に操作を戻す。
2. 試運転で確認したソースとZIPを指定し、次のコマンドを実行する。対象のブラウザタブは1つにしておく。

   ```sh
   python3 delivery/launchtower.py chrome-draft /path/to/repo /path/to/release.zip --publisher PUBLISHER_ID --item ITEM_ID
   ```

3. 返ったJSONの `chrome_draft.browser_script` を Codex の `cua_repl` で実行する。これはブラウザツールに渡すスクリプトで、ページの開発者コンソールには貼らない。コマンドの実行とブラウザ手順の実行は各1回で済む。表示中のアイテムを名前とIDで照合し、パッケージをアップロードしてドラフト CRX のリビジョンと版を確認する。日英の詳しい説明とカテゴリを下書き保存し、ページを開き直して照合する。
4. 結果が `draft_verified` なら掲載文・カテゴリとパッケージを読み戻し済み。 `draft_saved_with_differences` は保存済みで、既存のプライバシー申告や配布に確認を要する差分が残っている。画像は既存の日英スクリーンショットの枚数を比較する。画像、申告、配布の設定は保持する。宣誓は本人が行う。
5. 版が変わっても main.crx の URL 末尾の番号が変わらない場合がある。この番号は途中の変更検知と再開時の照合に使う。番号の変化にかかわらず、再開時も含め毎回、ブラウザ手順がドラフト CRX を取得し、Launch Tower が開いたこのMacの一時照合ページに渡す。CRXと元のZIPが一致すれば同じブラウザ手順で保存・読み戻しまで進む。Googleが追加した検証ファイルと正規の更新URLだけを照合から除外する。照合ページはループバック接続専用で、一度の照合後か、使わずに5分経過した時点で終了する。
6. 中断時はZIPを直ちに再送しない。確認済みのリビジョンがあれば `--resume-revision` を付けて再開できる。現在のドラフト CRX を取得できる場合は `--resume-crx` も付けると、再開手順を生成する前に内容を照合できる。

本人確認・登録・支払い・宣誓のほか、既存アイテムがない場合やダッシュボードの表示が異なる場合は停止する。ブラウザ手順には審査提出・公開の操作がない。公開中のアイテムを更新するには、別の手順と新しい版番号が必要になる。参照したストア公式資料は [既存アイテムの更新](https://developer.chrome.com/docs/webstore/update)。
