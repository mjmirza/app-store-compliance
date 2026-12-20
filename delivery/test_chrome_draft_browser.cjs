const assert = require("node:assert/strict");
const test = require("node:test");
const run = require("./chrome_draft_browser.js");

const publisher = "00000000-0000-0000-0000-000000000000";
const item = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const root = "https://chrome.google.com/u/2/webstore/devconsole/" + publisher;
const edit = root + "/" + item + "/edit";
const instructions = root + "/" + item + "/testcredentials";
const labels = ["日本語 – ja （デフォルト）", "英語 – en"];

function fixture({ distributionGap = false, privacyGap = false, emptyImages = false, discovery, disabled = false, warning = false, failAudit = false, target = edit, wrongId = false, rejectUpload = false, sameRevision = false, mismatch = false } = {}) {
    let url = target;
    let archived = false;
    let revision = "3";
    let locale = "ja";
    let category = "ツール";
    let dirty = false;
    let saved = false;
    const shots = { ja: 0, en: 0 };
    const assets = new Set();
    const descriptions = { ja: "旧", en: "Old" };
    const events = [];
    const labelsChecked = new Set(["ウェブ履歴", "ウェブサイトのコンテンツ", "料金なし", "公開"]);
    let purpose = privacyGap ? "" : "用途";
    if (privacyGap) {
        labelsChecked.delete("ウェブ履歴");
        labelsChecked.add("位置情報");
    }
    let allRegions = !distributionGap;
    if (distributionGap) {
        labelsChecked.delete("料金なし");
        labelsChecked.delete("公開");
    }
    const pageNames = { パッケージ: "/package", ストアの掲載情報: "/listing", プライバシー: "/privacy", 販売地域: "/distribution", テスト手順: "/instructions", ステータス: "/status" };
    const plan = { publisher, item, resumeRevision: null, comparisonUrl: "http://127.0.0.1:50505/", package: { archive: "/tmp/app.zip", version: "0.1.0" },
        listing: { ja: { name: "Test", summary: "概要", description: "新", screenshotCount: 1 },
            en: { name: "Test", summary: "Summary", description: "New", screenshotCount: 1 } },
        privacy: { purpose: "用途", policy: "https://example.com/privacy", justifications: {}, selected: ["Web history", "Website content"] } };

    const locator = (kind, name, visible = false) => ({
        filter: options => locator(kind, name, options.visible),
        and: (other) => other,
        first: () => locator(kind, name),
        count: async () => {
            if (emptyImages && kind === "img") return name instanceof RegExp ? shots[locale] : Number(assets.has(name));
            return ["alert", "invalid"].includes(kind) ? 0 : 1;
        },
        waitFor: async () => {
            if (name === "このドラフトは公開されていません。") assert.equal(visible, true);
            if (discovery === "wrongSummary" && name === "Summary") throw Error();
            if (name === "ストアの掲載情報" && rejectUpload && url.endsWith("/package")) throw Error("upload rejected");
            if (name === "アイテムが保存されました。") assert.ok(saved);
        },
        innerText: async () => kind === "combobox" ? (name === "カテゴリ" ? category : labels[locale === "ja" ? 0 : 1]) : "ドラフト " + item,
        getAttribute: async () => name === "すべての地域" ? String(allRegions) : name === "main.crx"
            ? "/webstore/download/" + item + "/revision/__DRAFT/package/main/crx/" + revision
            : wrongId ? edit.replace(item, "b".repeat(32)) : edit,
        isVisible: async () => true,
        isEnabled: async () => name === "審査のため送信" ? !disabled : dirty,
        evaluate: async (fn) => fn({ value: kind === "label" ? (String(name).includes("単一") ? purpose : "https://example.com/privacy") : descriptions[locale],
            checked: labelsChecked.has(name) }),
        evaluateAll: async (fn) => fn(kind === "textbox" ? [{value:"ok"}] : [{ checked: true }, { checked: true }, { checked: true }]),
        fill: async (value) => {
            if (kind === "label") { purpose = value; dirty = true; events.push("purpose"); return; }
            descriptions[locale] = value; dirty = true; events.push("fill:" + locale); },
        click: async () => {
            if (kind === "radio" || name === "すべての地域") {
                assert.ok(url.endsWith("/distribution"));
                assert.ok(["料金なし", "公開", "すべての地域"].includes(name));
                if (name === "すべての地域") allRegions = !allRegions;
                else labelsChecked.add(name);
                events.push(name);
                dirty = true;
            }
            if (kind === "checkbox") {
                assert.ok(["ウェブ履歴", "位置情報"].includes(name));
                if (labelsChecked.has(name)) labelsChecked.delete(name);
                else labelsChecked.add(name);
                dirty = true;
                events.push(name);
            }
            if (kind === "link") url = typeof name === "string" && name in pageNames ? edit + pageNames[name] : edit;
            if (kind === "link" && name === "テスト手順") url = instructions;
            if (kind === "option" && labels.includes(name)) locale = name === labels[0] ? "ja" : "en";
            if (kind === "option" && name === "アート＆デザイン") { category = name; dirty = true; }
            if (kind === "button" && name instanceof RegExp) {
                assert.match(String(name), /ここに画像をドロップ/);
                return;
            }
            if (kind === "button") {
                if (name === "新しいアイテムを追加") return events.push("add");
                assert.ok(["新しいパッケージをアップロード", "ファイルを選択", "下書きとして保存する"].includes(name));
                if (name === "下書きとして保存する") { events.push("save"); saved = true; dirty = false; }
            }
        },
    });
    const tab = {
        url: async () => url,
        goto: async (next) => { url = next; },
        reload: async () => events.push("reload"),
        markDeliverable: async () => events.push("deliverable"),
        markHandoff: async () => events.push("handoff"),
        requestUserTakeover: async (reason) => events.push(reason),
        playwright: {
            getByRole: (kind, { name } = {}) => locator(kind, name),
            getByText: (name) => locator("text", name),
            getByLabel: (name) => locator("label", name),
            locator: () => locator("invalid"),
            domSnapshot: async () => (warning ? "警告" : "") + (allRegions ? 'option "すべての地域" [selected]' : ""),
            waitForEvent: async (event) => event === "download"
                ? { path: async () => { events.push("download"); return "/tmp/draft.crx"; } }
                : ({ setFiles: async (files) => {
                if (files[0].endsWith(".png")) {
                    assert.ok(url.endsWith("/listing"));
                    dirty = true;
                    if (files[0] === locale + ".png") shots[locale]++;
                    else assets.add(files[0] === "icon.png" ? "ショップ アイコン" : "プロモーション タイル（小）");
                    events.push(files[0]);
                    return;
                }
                assert.deepEqual(files, ["/tmp/app.zip"]);
                events.push("upload");
                if (!rejectUpload) { if (!sameRevision) revision = "4"; url = edit; }
            } }),
        },
    };
    const reports = [];
    const comparison = {
        goto: async (url) => assert.equal(url, plan.comparisonUrl),
        url: async () => plan.comparisonUrl,
        close: async () => events.push("comparison_closed"),
        playwright: {
            locator: (selector) => ({ click: async () => assert.equal(selector, 'input[type="file"]') }),
            waitForEvent: async (event) => {
                assert.equal(event, "filechooser");
                return { setFiles: async (files) => assert.deepEqual(files, ["/tmp/draft.crx"]) };
            },
            getByRole: (role, { name } = {}) => {
                if (role === "status") return { innerText: async () => mismatch ? "Package comparison failed" : "Package matched" };
                assert.equal(role, "button");
                assert.equal(name, "Compare package");
                return { click: async () => events.push("compare") };
            },
            getByText: () => ({ waitFor: async () => {} }),
        },
    };
    const records = [];
    const audit = {
        goto: async (url) => assert.equal(url, plan.comparisonUrl + "evidence"),
        url: async () => plan.comparisonUrl + "evidence",
        close: async () => {},
        playwright: {
            getByRole: (kind, {name}) => kind === "textbox"
                ? { fill: async (data) => records.push(JSON.parse(data)) }
                : { click: async () => assert.equal(name, "Save evidence") },
            getByText: () => ({ waitFor: async () => { if (failAudit) throw Error(); } }),
        },
    };
    const pending = [];
    if (discovery) {
        plan.item = plan.publisher = null;
        const base = "https://chrome.google.com/webstore/devconsole";
        const alternate = base + "/register?authuser=2&pageId=none";
        const makeProbe = (registered, second = false) => ({
            ...tab,
            id: "probe",
            goto: async (next) => {
                assert.equal(next, second ? alternate : base);
                if (registered) url = root;
            },
            url: async () => registered ? url : base + "/register",
            getAXState: async () => "link Value: accounts.google.com/Logout\nlink Value: " + alternate.slice(8),
            close: async () => {},
            playwright: { ...tab.playwright, getByText: name => String(name).includes("アイテムはありません")
                ? { isVisible: async () => discovery === "empty" } : locator("text", name), getByRole: (kind, options = {}) => {
                const name = options.name;
                if (String(name).includes("Google アカウント")) return { click: async () => {} };
                if (kind === "listbox") return { getByRole: () => ({ count: async () => 1 }) };
                if (name === "アーカイブ済み") return { getAttribute: async () => String(archived), click: async () => { archived = true; } };
                if (name === "アイテムのページ間の移動")
                    return { innerText: async () => discovery === "partial" ? "10 件中 1～1 件のアイテム"
                        : "navigate_before\n1 件中 1～1 件のアイテム\nnavigate_next" };
                if (discovery === "empty" && name === "次のページ") return { count: async () => 0 };
                if (discovery === "empty" && kind === "table") return { getByRole: () => ({ count: async () => 0 }) };
                if (kind === "table") return { getByRole: () => ({ evaluateAll: async fn => {
                    assert.ok(archived);
                    const title = discovery === "one" ? "Ｔｅｓｔ" : "Other";
                    return fn([{ innerText: title + "\nバージョン 1" }]);
                } }) };
                if (name === "次のページ") return { waitFor: async () => {}, isEnabled: async () => discovery === "paging" };
                if (kind === "link" && name instanceof RegExp) {
                    assert.ok(name.test("Test バージョン 0.1.1"));
                    return { ...locator(kind, name), count: async () => discovery === "duplicate" ? 2 : 1 };
                }
                return locator(kind, name);
            } },
        });
        pending.push(makeProbe(false), makeProbe(discovery !== "none", true));
    }
    const cua = { getBrowser: async () => ({
        tabs: { list: async () => [{ url, id: "tab" }], get: async () => tab, new: async () => pending.shift() || (events.at(-1) === "download" ? comparison : audit) },
    }) };
    const execute = () => run(cua, { documentation: { get: async () => "" } }, plan, (result) => reports.push(result));
    return { events, reports, plan, execute, records };
}

test("uploads once, saves both locales, and reads the saved draft", async () => {
    const f = fixture();
    await f.execute();
    assert.deepEqual(f.events, ["upload", "download", "compare", "comparison_closed", "fill:ja", "save", "fill:en", "save", "reload", "deliverable"]);
    assert.deepEqual(f.reports.at(-1), { state: "draft_verified", revision: "4", version: "0.1.0",
        saved: ["ja", "en"], evidence: "saved", issues: [], preflight: "passed", differences: [], submitted: false, published: false });
    f.plan.resumeRevision = "4";
    f.events.length = 0;
    await f.execute();
    assert.deepEqual(f.events, ["download", "compare", "comparison_closed", "reload", "deliverable"]);
});

test("stops before writing if the item ID differs", async () => {
    const f = fixture({ wrongId: true });
    await f.execute();
    assert.deepEqual(f.events, ["handoff"]);
    assert.equal(f.reports.at(-1).stage, "account");
});

test("does not save or retry after an indeterminate upload", async () => {
    const f = fixture({ rejectUpload: true });
    await f.execute();
    assert.deepEqual(f.events, ["upload", "handoff"]);
    assert.equal(f.reports.at(-1).stage, "upload");
});

test("developer registration requires the owner", async () => {
    const f = fixture({ target: "https://chrome.google.com/webstore/devconsole/register" });
    await f.execute();
    assert.deepEqual(f.events, ["handoff", "other"]);
    assert.equal(f.reports.at(-1).state, "owner_action");
});


test("same revision verifies the CRX and completes in one browser invocation", async () => {
    const f = fixture({ sameRevision: true });
    await f.execute();
    assert.deepEqual(f.events, ["upload", "download", "compare", "comparison_closed", "fill:ja", "save",
        "fill:en", "save", "reload", "deliverable"]);
    assert.deepEqual(f.reports.at(-1), { state: "draft_verified", revision: "3", version: "0.1.0",
        saved: ["ja", "en"], evidence: "saved", issues: [], preflight: "passed", differences: [], submitted: false, published: false });
});

test("a same-revision mismatch stops before any draft write", async () => {
    const f = fixture({ sameRevision: true, mismatch: true });
    await f.execute();
    assert.deepEqual(f.events, ["upload", "download", "compare", "comparison_closed", "handoff"]);
    assert.equal(f.reports.at(-1).stage, "package_comparison");
});

for (const resume of [false, true]) {
    test("rejects mismatched CRX on " + (resume ? "resume" : "changed revision"), async () => {
        const f = fixture({ mismatch: true });
        if (resume) f.plan.resumeRevision = "3";
        await f.execute();
        assert.deepEqual(f.events, [...(resume ? [] : ["upload"]), "download", "compare", "comparison_closed", "handoff"]);
        assert.equal(f.reports.at(-1).stage, "package_comparison");
    });
}

test("reports dashboard warnings and disabled submission without clicking it", async () => {
    const f = fixture({ disabled: true, warning: true });
    await f.execute();
    assert.equal(f.reports.at(-1).preflight, "attention");
    assert.ok(f.records[0].issues.includes("listing_en.review_disabled"));
    assert.ok(f.records[0].issues.includes("privacy.warning"));
    assert.equal(f.records[0].pages.length, 7);
});

test("evidence failure cannot report success", async () => {
    const f = fixture({ failAudit: true });
    await f.execute();
    assert.equal(f.reports.at(-1).state, "evidence_failed");
    assert.equal(f.events.filter(e => e === "upload").length, 1);
});

test("only accepts test instructions for the expected item", async () => {
    const f = fixture({ target: instructions });
    await f.execute();
    assert.equal(f.reports.at(-1).preflight, "passed");
    const wrong = fixture({ target: instructions.replace(item, "b".repeat(32)) });
    await wrong.execute();
    assert.equal(wrong.reports.at(-1).state, "dashboard_required");
    assert.deepEqual(wrong.events, []);
});

test("discovers a registered session from registration without IDs", async () => {
    const f = fixture({ discovery: "one" });
    await f.execute();
    assert.equal(f.reports[0].sessions, 2);
    assert.equal(f.reports.at(-1).preflight, "passed");
    assert.equal(f.records[0].item, item);
    assert.equal(f.events.filter(e => e === "upload").length, 1);
});

for (const discovery of ["duplicate", "paging", "none", "wrongSummary"]) {
    test("discovery stops before uploading: " + discovery, async () => {
        const f = fixture({ discovery });
        await f.execute();
        assert.equal(f.reports.at(-1).preflight, "incomplete");
        assert.ok(!f.events.includes("upload"));
    });
}

test("adds missing assets in order and skips populated slots", async () => {
    for (const emptyImages of [true, false]) {
        const f = fixture({ emptyImages });
        f.plan.images = { icon: "icon.png", promo: "promo.png", ja: ["ja.png"], en: ["en.png"] };
        await f.execute();
        assert.equal(f.reports.at(-1).preflight, "passed");
        assert.deepEqual(f.records[0].imagesAdded, emptyImages ? ["icon", "promo", "ja1", "en1"] : []);
        assert.deepEqual(f.events.filter(e => e.endsWith(".png")), emptyImages ? ["icon.png", "promo.png", "ja.png", "en.png"] : []);
    }
});

test("writes only approved privacy differences and reloads without certifying", async () => {
    for (const apply of [false, true]) {
        const f = fixture({ privacyGap: true });
        f.plan.applyPrivacy = apply;
        await f.execute();
        assert.equal(f.reports.at(-1).preflight, apply ? "passed" : "attention");
        assert.equal(f.records[0].saved.includes("privacy"), apply);
        assert.deepEqual(f.events.filter(e => ["purpose", "ウェブ履歴", "位置情報"].includes(e)),
            apply ? ["purpose", "位置情報", "ウェブ履歴"] : []);
        assert.equal(f.events.filter(e => e === "reload").length, apply ? 2 : 1);
    }
});

test("distribution changes require an explicit plan, save once, and do not toggle an existing selection", async () => {
    for (const gap of [true, false]) for (const apply of [true, false]) {
        const f = fixture({ distributionGap: gap });
        if (apply) f.plan.distribution = { price: "free", visibility: "public", regions: "all" };
        await f.execute();
        const labels = ["料金なし", "公開", "すべての地域"];
        assert.deepEqual(f.events.filter(e => labels.includes(e)), gap && apply ? labels : []);
        assert.equal(f.records[0].saved.includes("distribution"), gap && apply);
        assert.equal(f.reports.at(-1).preflight, gap && !apply ? "attention" : "passed");
    }
});

test("fills all three sections and reads back the draft in one run", async () => {
    const f = fixture({ discovery: "one", emptyImages: true, privacyGap: true, distributionGap: true });
    f.plan.images = { icon: "icon.png", promo: "promo.png", ja: ["ja.png"], en: ["en.png"] };
    f.plan.applyPrivacy = true;
    f.plan.distribution = { price: "free", visibility: "public", regions: "all" };
    await f.execute();
    assert.deepEqual(f.records[0].saved, ["ja", "en", "privacy", "distribution"]);
    assert.equal(f.reports.at(-1).preflight, "passed");
    assert.equal(f.events.filter(e => e === "upload").length, 1);
    assert.equal(f.reports.at(-1).submitted, false);
    assert.equal(f.reports.at(-1).published, false);
});

for (const discovery of ["one", "partial", "paging", "none"]) {
    test("initial creation blocks duplicates or incomplete inventory: " + discovery, async () => {
        const f = fixture({ discovery });
        f.plan.createNew = true;
        await f.execute();
        assert.equal(f.reports.at(-1).state, "dashboard_required");
        assert.ok(!f.events.includes("add") && !f.events.includes("upload"));
    });
}
for (const rejectUpload of [true, false]) {
    test("initial item uploads exactly once including uncertain result: " + rejectUpload, async () => {
        const f = fixture({ discovery: "new", rejectUpload });
        f.plan.createNew = true;
        await f.execute();
        assert.deepEqual(f.events.filter(e => ["add", "upload"].includes(e)), ["add", "upload"]);
        assert.equal(f.reports.at(-1).state, rejectUpload ? "stopped" : "draft_verified");
        assert.equal(f.events.includes("download"), !rejectUpload);
    });
}

test("explicit empty inventory permits first upload", async () => {
    const f = fixture({ discovery: "empty" });
    f.plan.createNew = true;
    await f.execute();
    assert.equal(f.reports.at(-1).state, "draft_verified");
});

for (const mode of ["signed-in", "first-login", "denied"]) {
    test("isolated Chrome authentication before any upload: " + mode, async () => {
        const { authenticatedBrowser } = require("./chrome_driver.cjs");
        let signedIn = mode === "signed-in";
        const events = [];
        const page = {
            goto: async url => assert.equal(url, "https://chrome.google.com/webstore/devconsole"),
            url: () => signedIn ? root : "https://accounts.google.com/signin",
            waitForURL: async match => {
                assert.ok(!match(new URL("https://example.com/webstore/devconsole/" + publisher)));
                assert.ok(!match(new URL(edit)));
                assert.ok(match(new URL(page.url())));
            },
        };
        const context = { pages: () => [page], close: async () => events.push("close") };
        const result = await authenticatedBrowser(async () => context, async () => {
            events.push("native");
            signedIn = mode === "first-login";
        });
        assert.equal(result, signedIn ? context : null);
        assert.deepEqual(events, mode === "signed-in" ? [] : mode === "denied"
            ? ["close", "native", "close"] : ["close", "native"]);
    });
}

test("standalone distinguishes the distribution article from its region heading", async () => {
    const { makeBrowser } = require("./chrome_driver.cjs");
    const page = { getByLabel() {}, getByText() {}, locator() {}, waitForEvent() {},
        getByRole: (role, options) => ({role, options}) };
    const tab = await makeBrowser({ pages: () => [page] }, () => {}).tabs.new();
    const label = {name: "販売地域", exact: true};
    assert.deepEqual(tab.playwright.getByRole("heading", label).options, {...label, level: 2});
    assert.deepEqual(tab.playwright.getByRole("link", label).options, label);
});
