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
