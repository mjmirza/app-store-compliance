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
                            .foregroundStyle(.secondary)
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
        .background(Color(nsColor: .windowBackgroundColor))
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
            .buttonStyle(.borderedProminent)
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
                    symbol("plus.app", label: "登録する")
                    Image(systemName: "arrow.right").foregroundStyle(.secondary)
                    symbol("checklist", label: "確かめる")
                    Image(systemName: "arrow.right").foregroundStyle(.secondary)
                    symbol("square.and.pencil", label: "記録する")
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
                    Image(systemName: "plus.circle").font(.largeTitle)
                }
            case .practice:
                mockCard {
                    Text("配信の工程").font(.callout).foregroundStyle(.secondary)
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
                    Text("配信する版の入力欄").font(.callout).foregroundStyle(.secondary)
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
            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.secondary.opacity(0.22)))
    }
    private var description: String {
        switch page {
        case .welcome: "アプリを登録し、確かめ、記録する流れ。"
        case .stores: "対応するストア。App Store、Google Play、Mac App Store。"
        case .start: "追加するアプリの見本。"
        case .practice: "次の作業として配信の設定を開くカード。"
        case .practiceResult: "配信設定の入力欄が開いた見本。実案件はこのあと登録します。"
        }
    }
}
