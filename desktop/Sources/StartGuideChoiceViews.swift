import SwiftUI

/// Boxes to tick for a question answered with a list of codes. Long lists get a search field and scroll.
struct ChoiceBoxes: View {
    let title: String
    let choices: [StartGuideChoices.Choice]
    let exclusive: [String]
    @Binding var answer: String
    @State private var words = ""

    var body: some View {
        let picked = StartGuideChoices.chosen(answer)
        VStack(alignment: .leading, spacing: 6) {
            if choices.count > 20 {
                TextField("名前で探す", text: $words)
                    .textFieldStyle(.roundedBorder).frame(maxWidth: 260)
                    .accessibilityLabel("\(title)を名前で探す")
            }
            let grid = LazyVGrid(columns: [GridItem(.adaptive(minimum: 260), alignment: .leading)], alignment: .leading, spacing: 4) {
                ForEach(StartGuideChoices.filtered(choices, by: words), id: \.value) { choice in
                    Toggle(choice.label, isOn: Binding(
                        get: { picked.contains { $0.caseInsensitiveCompare(choice.value) == .orderedSame } },
                        set: { answer = StartGuideChoices.toggled(answer, value: choice.value, on: $0, exclusive: exclusive) }))
                    .toggleStyle(.checkbox)
                }
            }
            if choices.count > 20 {
                ScrollView { grid.padding(.vertical, 4) }.frame(height: 180)
            } else {
                grid
            }
            if !picked.isEmpty {
                let names = picked.map { code in choices.first { $0.value.caseInsensitiveCompare(code) == .orderedSame }?.label ?? code }
                Text("選んだもの: " + names.joined(separator: "、")).font(.caption)
            }
        }
    }
}

/// The in-app products, one row each: ID, kind, price and, for a subscription, how often it renews.
struct ProductRows: View {
    let builder: StartGuideReport.ProductBuilder
    @Binding var answer: String
    @State private var rows: [StartGuideChoices.Product] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach($rows) { $row in
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        TextField("商品ID（例 pro_unlock）", text: $row.productID)
                            .textFieldStyle(.roundedBorder).frame(width: 200).accessibilityLabel("商品ID")
                        Picker("種類", selection: $row.type) {
                            Text("種類を選ぶ").tag("")
                            ForEach(builder.types, id: \.value) { Text($0.label).tag($0.value) }
                        }
                        .labelsHidden().frame(width: 220).accessibilityLabel("種類")
                        Button("この商品を消す", systemImage: "minus.circle") { rows.removeAll { $0.id == row.id } }
                            .labelStyle(.iconOnly).buttonStyle(.borderless)
                    }
                    HStack {
                        TextField("通貨", text: $row.currency)
                            .textFieldStyle(.roundedBorder).frame(width: 64).accessibilityLabel("通貨（例 JPY）")
                        TextField("金額", text: $row.amount)
                            .textFieldStyle(.roundedBorder).frame(width: 100).accessibilityLabel("金額")
                        if builder.repeating.contains(row.type) {
                            Picker("更新の間隔", selection: $row.period) {
                                Text("間隔を選ぶ").tag("")
                                ForEach(builder.periods, id: \.value) { Text($0.label).tag($0.value) }
                            }
                            .frame(width: 240)
                        }
                    }
                }
                .padding(8)
                .background(RoundedRectangle(cornerRadius: 8).strokeBorder(Color.subtle.opacity(0.3)))
            }
            Button("商品を足す", systemImage: "plus") { rows.append(StartGuideChoices.Product()) }
        }
        .onAppear { if rows.isEmpty { rows = StartGuideChoices.products(answer) } }
        .onChange(of: rows) { _, new in answer = StartGuideChoices.encoded(new, repeating: builder.repeating) }
    }
}

/// One question's answer field: boxes to tick, product rows, a menu or a text field, chosen from what the engine sent.
struct QuestionInput: View {
    let question: StartGuideReport.Question
    var allowsBlank = true
    @Binding var answer: String

    var body: some View {
        if let boxes = question.boxes {
            ChoiceBoxes(title: question.title, choices: boxes, exclusive: question.exclusive ?? [], answer: $answer)
        } else if let builder = question.builder {
            ProductRows(builder: builder, answer: $answer)
        } else if question.options.isEmpty {
            TextField(question.title, text: $answer, prompt: Text(""))
                .labelsHidden().textFieldStyle(.roundedBorder).accessibilityLabel(question.title)
        } else {
            Picker(question.title, selection: $answer) {
                if allowsBlank { Text("未記入").tag("") }
                ForEach(question.options, id: \.value) { option in Text(option.label).tag(option.value) }
            }
            .labelsHidden()
        }
    }
}
