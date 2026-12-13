import Foundation

// 各ストアの名称は文字で参照するだけで、公式のロゴ・バッジ・アイコンは使わない。
// 根拠: Appleの商標ガイドライン（名称の参照と帰属表示）、Google Play のブランドガイド。
// 準備中として名前だけ並べるストア（Chrome ウェブストアなど）は、権利者を個別に書かず、各社の商標として扱う。
enum TrademarkNotice {
    static let text = """
    App Store、Mac App Store は Apple Inc. のサービスマークです。
    Google Play は Google LLC の商標です。
    Chrome、Microsoft Store、Microsoft Edge、Firefox は、各社の商標または登録商標です。
    StoreGate は独立したアプリで、これらの各社の提供・承認・後援を受けていません。
    """
}
