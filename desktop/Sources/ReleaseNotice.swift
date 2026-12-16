import Foundation
import UserNotifications

/// アプリを見ていない間に進んだことを、macOSの通知で知らせる。中身はアプリ名・版・状態だけで、ストアの応答やログは載せない。
@MainActor
enum ReleaseNotice {
    /// 通知の許可を求める。本人が自動の作業を始めたときだけ呼ぶ（起動しただけでは聞かない）。2回目からは何も出ない。
    static func allow() {
        #if !LAUNCHTOWER_UI_CHECK
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { @Sendable _, _ in }
        #endif
    }

    static func post(title: String, body: String) {
        #if !LAUNCHTOWER_UI_CHECK
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
        #endif
    }
}
