import Foundation

// 各ストアの名称は文字で参照するだけで、公式のロゴ・バッジ・アイコンは使わない。
// 根拠: Appleの商標ガイドライン（名称の参照と帰属表示）、Google Play のブランドガイド。
// 準備中として名前だけ並べるストアと端末（Chrome ウェブストア、Steam など）は、数が多く入れ替わるので、
// 権利者を個別に書かず、各社の商標としてまとめて扱う。
enum TrademarkNotice {
    static let text = """
    App Store、Mac App Store は Apple Inc. のサービスマークです。
    Google Play は Google LLC の商標です。
    そのほか、準備中として表示するストア名・製品名は、各社の商標または登録商標です。
    Launch Tower は独立したアプリで、これらの各社の提供・承認・後援を受けていません。
    """
}
