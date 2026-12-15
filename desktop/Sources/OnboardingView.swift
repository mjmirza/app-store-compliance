import AppKit
import SwiftUI

enum OnboardingDestination: Equatable { case projects, createProject }

@MainActor
struct OnboardingView: View {
    @ObservedObject var store: OnboardingStore
    let finish: (OnboardingDestination) -> Void
    @AccessibilityFocusState private var headingFocused: Bool
    @State private var closed = false

    private var page: OnboardingPage { store.state.page }
    private var isLast: Bool { page == .start || page == .practiceResult }

    var body: some View {
        VStack(spacing: 16) {
            header
            ScrollView {
                VStack(spacing: 22) {
                    artwork.frame(height: 200)
                    Text(page.title)
                        .font(.largeTitle.weight(.semibold))
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityAddTraits(.isHeader)
                        .accessibilityFocused($headingFocused)
                        .accessibilitySortPriority(3)
                    if !page.subtitle.isEmpty {
                        Text(page.subtitle)
                            .font(.title3)
                            .foregroundStyle(Color.subtle)
                            .multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilitySortPriority(2)
                    }
                }
                .frame(maxWidth: 620)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 24)
            }
            .frame(maxHeight: .infinity)
            if let problem = store.problem {
                VStack(alignment: .leading, spacing: 8) {
                    WorkNotice(text: problem)
                    Button("進み具合を読み直す") { store.reload() }
                }
            }
            footer.frame(minHeight: 48)
        }
        .padding(.horizontal, 36)
        .padding(.vertical, 22)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .task(id: page) {
            store.visit()
            headingFocused = true
        }
        .onDisappear { store.leave() }
    }

    private var header: some View {
        HStack {
            Button("戻る", systemImage: "chevron.left") { _ = store.back() }
                .buttonStyle(.borderless)
                .foregroundStyle(.primary)
                .keyboardShortcut(.leftArrow, modifiers: [])
                .disabled(store.state.index == 0 || store.problem != nil)
                .opacity(store.state.index == 0 ? 0 : 1)
                .accessibilityHidden(store.state.index == 0)
            Spacer()
            HStack(spacing: 8) {
                ForEach(Array(store.state.pages.enumerated()), id: \.element) { index, _ in
                    Capsule()
                        .fill(index == store.state.index ? Color.primary : Color.secondary.opacity(0.35))
                        .frame(width: index == store.state.index ? 18 : 7, height: 7)
                }
            }
            .accessibilityHidden(true)
            Spacer()
            Button(store.problem == nil ? "スキップ" : "保存せず閉じる") {
                if store.problem != nil || store.finish(.skipped) { close(.projects) }
            }
            .buttonStyle(.borderless)
            .foregroundStyle(.primary)
            .keyboardShortcut(.cancelAction)
        }
        .accessibilitySortPriority(-1)
    }

    @ViewBuilder private var artwork: some View {
        if page == .practice {
            Button { practice() } label: { OnboardingArtwork(page: page) }
                .buttonStyle(.plain)
                .accessibilityLabel("次の作業「配信の設定」を開く")
                .accessibilityHint("押すと、作業画面の見本が開きます。")
                .disabled(store.problem != nil)
        } else {
            OnboardingArtwork(page: page).accessibilitySortPriority(1)
        }
    }

    @ViewBuilder private var footer: some View {
        if page == .practice {
            Button("あとで試す") {
                if store.finish(.deferred) { close(.projects) }
            }
            .buttonStyle(.borderless)
            .foregroundStyle(.primary)
            .disabled(store.problem != nil)
        } else {
            Button {
                if !isLast { _ = store.advance(from: page) }
                else if store.finish(.completed) { close(.createProject) }
            } label: {
                Label(isLast ? "アプリを追加" : "次へ", systemImage: isLast ? "plus" : "arrow.right")
                    .padding(.horizontal, 16)
            }
            .buttonStyle(.borderedProminent).tint(.launchTowerFill)
            .controlSize(.large)
            .keyboardShortcut(.defaultAction)
            .disabled(store.problem != nil)
        }
    }

    private func practice() {
        guard store.practice() else { return }
        NSHapticFeedbackManager.defaultPerformer.perform(.levelChange, performanceTime: .now)
        _ = store.advance(from: .practice)
    }

    private func close(_ destination: OnboardingDestination) {
        guard !closed else { return }
        closed = true
        finish(destination)
    }
}

private struct OnboardingArtwork: View {
    let page: OnboardingPage

    var body: some View {
        Group {
            switch page {
            case .welcome:
                HStack(spacing: 20) {
                    symbol("plus.app", label: "発射台に立てる")
                    Image(systemName: "arrow.right").foregroundStyle(Color.subtle)
                    symbol("checklist", label: "点検する")
                    Image(systemName: "arrow.right").foregroundStyle(Color.subtle)
                    VStack(spacing: 12) {
                        RocketOutline()
                            .stroke(style: StrokeStyle(lineWidth: 3, lineCap: .round, lineJoin: .round))
                            .frame(width: 40, height: 56)
                            .frame(height: 56)
                        Text("打ち上げを見届ける").font(.callout)
                    }
                }
            case .stores:
                mockCard {
                    Label("App Store（iPhone・iPad）", systemImage: "iphone")
                    Label("Google Play（Android）", systemImage: "candybarphone")
                    Label("Mac App Store", systemImage: "laptopcomputer")
                }
            case .start:
                mockCard {
                    Label("あなたのアプリ", systemImage: "app.dashed").font(.title2.weight(.medium))
                }
            case .practice:
                mockCard {
                    Text("配信の工程").font(.callout).foregroundStyle(Color.subtle)
                    HStack {
                        Label(DeliveryStep.scope.title, systemImage: "arrow.right.circle.fill")
                            .font(.title2.weight(.medium))
                        Spacer()
                        Image(systemName: "arrow.right")
                    }
                }
            case .practiceResult:
                mockCard {
                    Label(DeliveryStep.scope.title, systemImage: "slider.horizontal.3").font(.headline)
                    Label("バージョン", systemImage: "pencil")
                    RoundedRectangle(cornerRadius: 6).fill(Color.secondary.opacity(0.12)).frame(height: 24)
                    Text("配信するバージョンの入力欄").font(.callout).foregroundStyle(Color.subtle)
                }
            }
        }
        .frame(maxWidth: 440, maxHeight: .infinity)
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(description)
    }

    private func symbol(_ name: String, label: String) -> some View {
        VStack(spacing: 12) {
            Image(systemName: name).font(.system(size: 48, weight: .light))
            Text(label).font(.callout)
        }
    }
    private func mockCard<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 14, content: content)
            .padding(24)
            .frame(maxWidth: .infinity, alignment: .leading)
            .readingGlass()
    }
    private var description: String {
        switch page {
        case .welcome: "アプリを発射台に立て、点検し、打ち上げを見届ける流れ。"
        case .stores: "対応する発射場。App Store、Google Play、Mac App Store。"
        case .start: "発射台に立てるアプリの見本。"
        case .practice: "次の作業として配信の設定を開くカード。"
        case .practiceResult: "配信設定の入力欄が開いた見本。実際のアプリはこのあと追加します。"
        }
    }
}

/// 線画のロケット。SF Symbols に該当する記号がないため自作する。
private struct RocketOutline: Shape {
    func path(in r: CGRect) -> Path {
        func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: r.minX + r.width * x, y: r.minY + r.height * y) }
        var p = Path()
        // 胴体
        p.move(to: pt(0.5, 0))
        p.addCurve(to: pt(0.82, 0.55), control1: pt(0.72, 0.15), control2: pt(0.82, 0.35))
        p.addLine(to: pt(0.82, 0.78))
        p.addLine(to: pt(0.18, 0.78))
        p.addLine(to: pt(0.18, 0.55))
        p.addCurve(to: pt(0.5, 0), control1: pt(0.18, 0.35), control2: pt(0.28, 0.15))
        p.closeSubpath()
        // 左右の翼
        p.move(to: pt(0.18, 0.55)); p.addLine(to: pt(0, 0.8)); p.addLine(to: pt(0.18, 0.78))
        p.move(to: pt(0.82, 0.55)); p.addLine(to: pt(1, 0.8)); p.addLine(to: pt(0.82, 0.78))
        // 窓
        p.addEllipse(in: CGRect(x: r.minX + r.width * 0.4, y: r.minY + r.height * 0.3, width: r.width * 0.2, height: r.width * 0.2))
        // 炎
        p.move(to: pt(0.36, 0.86)); p.addLine(to: pt(0.5, 1)); p.addLine(to: pt(0.64, 0.86))
        return p
    }
}
