module.exports = async function updateChromeDraft(cua, agent, plan, report) {
    const root = "/webstore/devconsole";
    const origin = "https://chrome.google.com";
    const normalizePath = (url) => url.pathname.replace(/^\/u\/\d+(?=\/)/, "").replace(/\/$/, "");
    const browser = await cua.getBrowser({ id: "iab" });
    let stage = "account", previousRevision, uploadedRevision;
    const imagesAdded = [], saved = [], pages = [], issues = [], differences = [];
    const finish = async (outcome) => {
        const data = { item: plan.item, state: outcome.state, stage, previousRevision, revision: uploadedRevision,
            imagesAdded, saved, pages, issues, differences: differences.length };
        let audit;
        try {
            if (!/^http:\/\/127\.0\.0\.1:\d+\/$/.test(plan.comparisonUrl)) throw Error();
            audit = await browser.tabs.new();
            const url = plan.comparisonUrl + "evidence";
            await audit.goto(url);
            if (await audit.url() !== url) throw Error();
            const ui = audit.playwright;
            await ui.getByRole("textbox", { name: "Audit JSON" }).fill(JSON.stringify(data));
            await ui.getByRole("button", { name: "Save evidence", exact: true }).click();
            await ui.getByText("Evidence saved", { exact: true }).waitFor({ timeout: 10000 });
        } catch {
            return report({ state: "evidence_failed", outcome, stage, issues });
        } finally {
            if (audit) await audit.close();
        }
        return report({ ...outcome, saved, issues, evidence: "saved",
            preflight: outcome.state.startsWith("draft_") ? (issues.length || differences.length ? "attention" : "passed") : "incomplete" });
    };
    const automatic = plan.publisher === null && plan.item === null;
    const listingName = plan.listing.ja.name;
    const itemName = new RegExp("^" + listingName.replace(/[.*+?^$()|[\]{}\\]/g, "\\$&") + " バージョン [0-9.]+$");
    const timeout = { timeout: 12000 };
    // Creation is a distinct, explicitly requested operation. Never infer it from a failed lookup.
    const create = plan.createNew === true;
    if (create && (!automatic || plan.resumeRevision !== null)) return finish({ state: "stopped" });
    const initialItem = async ({ probe, publisher }) => {
        const ui = probe.playwright;
        const button = name => ui.getByRole("button", { name, exact: true });
        const before = new URL(await probe.url());
        const empty = ui.getByText(/^(?:アイテムはありません|アイテムがありません|アイテムが見つかりませんでした)。?$/);
        const emptyAccount = async () => await empty.isVisible()
            && await ui.getByRole("table").getByRole("link").count() === 0
            && await button("次のページ").count() === 0;
        const archive = button("アーカイブ済み");
        if (await archive.getAttribute("aria-pressed") === "false") {
            await archive.click(timeout);
            // Wait for any visible loading indicator to clear before reading the rows.
            await ui.getByRole("progressbar").waitFor({ state: "hidden", ...timeout });
        }
        if (await archive.getAttribute("aria-pressed") !== "true") throw Error();
        const key = name => name.normalize("NFKC").toLowerCase().replace(/[\s\p{P}\p{Cf}]/gu, "");
        const targets = Object.values(plan.listing).map(entry => key(entry.name));
        const checkInventory = async () => {
            const address = new URL(await probe.url());
            if (address.origin !== origin || address.pathname !== before.pathname
                || normalizePath(address) !== root + "/" + publisher
                || await archive.getAttribute("aria-pressed") !== "true"
            ) throw Error();
            if (await emptyAccount()) return;
            if (await button("前のページ").isEnabled() || await button("次のページ").isEnabled()) throw Error();
            const range = await ui.getByRole("navigation", { name: "アイテムのページ間の移動" }).innerText(timeout);
            const names = await ui.getByRole("table", { name: "アイテム" }).getByRole("link")
                .evaluateAll(links => links.map(link => link.innerText.trim()));
            const n = names.length;
            if (range.replace(/\s/g, "").replace(/^navigate_before|navigate_next$/g, "") !== n + "件中" + (n ? 1 : 0) + "～" + n + "件のアイテム") throw Error();
            for (const label of names) {
                const name = key(label.match(/^(.+?)\s+バージョン\s+[0-9.]+$/s)?.[1] || "");
                if (!name || targets.some(t => !t || name.includes(t) || t.includes(name))) throw Error();
            }
        };
        await checkInventory();
        await agent.documentation.get("file-uploads");
        await checkInventory();
        await button("新しいアイテムを追加").click(timeout);
        const [chooser] = await Promise.all([
            ui.waitForEvent("filechooser", timeout), button("ファイルを選択").click(timeout),
        ]);
        if (new URL(await probe.url()).href !== before.href) throw Error();
        stage = "create";
        await chooser.setFiles([plan.package.archive]);
        await ui.getByRole("heading", { name: "ストアの掲載情報", exact: true }).waitFor({ timeout: 60000 });
        const after = new URL(await probe.url());
        const item = after.pathname.match(/\/([a-p]{32})\/edit(?:\/listing)?\/?$/)?.[1];
        if (after.origin !== origin || !item || !after.pathname.startsWith(before.pathname.replace(/\/$/, "") + "/" + item + "/edit"))
            throw Error();
        return { probe, publisher, item };
    };
    let discovered;
    if (automatic) {
        const probes = [];
        const matches = new Map();
        const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
        const open = async (url) => {
            const probe = await browser.tabs.new();
            probes.push(probe);
            await probe.goto(url);
            if (browser.dedicatedProfile) await probe.awaitAccount();
            return probe;
        };
        let keep;
        try {
            const first = await open(origin + root);
            const initial = new URL(await first.url());
            if (initial.origin === "https://accounts.google.com") {
                keep = first;
                await first.markHandoff();
                await finish({ state: "owner_action", stage });
                return first.requestUserTakeover("authentication");
            }
            if (initial.origin !== origin || !normalizePath(initial).startsWith(root + "/")) throw Error();
            // The standalone driver owns a dedicated, single-account Chrome profile.
            // Shared in-app sessions still need the account picker.
            const choices = new Set();
            if (!browser.dedicatedProfile) {
                const menu = first.playwright.getByRole("button", { name: /^Google アカウント/ });
                await menu.click(timeout);
                // Only follow the switch links exposed by Google's visible account widget.
                let loaded = false;
                for (let i = 0; i < 5; i++) {
                    const ax = await first.getAXState({ emit: false, disableDiffing: true });
                    if (!ax.includes("accounts.google.com/Logout")) continue;
                    loaded = true;
                    for (const [, path] of ax.matchAll(/link .*?Value: (chrome\.google\.com\/(?:u\/\d+\/)?webstore\/devconsole[^\s,]*)/g)) {
                        const url = new URL("https://" + path);
                        if (!url.searchParams.has("authuser")) continue;
                        if (url.origin !== origin || normalizePath(url) !== normalizePath(initial)
                            || !/^\d+$/.test(url.searchParams.get("authuser"))
                            || [...url.searchParams.keys()].some(k => !["authuser", "pageId"].includes(k))) throw Error();
                        choices.add(url.href);
                    }
                    break;
                }
                if (!loaded || choices.size > 10) throw Error();
                await menu.click(timeout);
            }
            for (const url of choices) await open(url);
            for (const probe of probes) {
                const address = new URL(await probe.url());
                const path = normalizePath(address);
                if (address.origin === "https://accounts.google.com") {
                    keep = probe;
                    await probe.markHandoff();
                    await finish({ state: "owner_action", stage });
                    return probe.requestUserTakeover("authentication");
                }
                if (address.origin !== origin) throw Error();
                if (path === root + "/register") continue;
                const publisher = path.slice(root.length + 1);
                if (!path.startsWith(root + "/") || !uuid.test(publisher)) throw Error();
                const ui = probe.playwright;
                await ui.getByRole("heading", { name: "アイテム", exact: true }).waitFor(timeout);
                const next = ui.getByRole("button", { name: "次のページ", exact: true });
                if (!create) await next.waitFor(timeout);
                if ((!create && await next.isEnabled()) || await ui.getByRole("listbox", { name: "投稿者のアカウント メニューを切り替え" })
                    .getByRole("option").count() !== 1) throw Error();
                if (create) {
                    if (matches.size) throw Error();
                    matches.set(publisher, { probe, publisher });
                    continue;
                }
                const links = ui.getByRole("link", { name: itemName });
                const count = await links.count();
                if (!count) continue;
                if (count !== 1 || await ui.getByRole("row").filter({ has: links, hasText: "ドラフト" }).count() !== 1)
                    throw Error();
                const href = new URL(await links.first().getAttribute("href", timeout), origin);
                const item = normalizePath(href).split("/").at(-2);
                if (href.origin !== origin || !/^[a-p]{32}$/.test(item)
                    || normalizePath(href) !== path + "/" + item + "/edit") throw Error();
                matches.set(publisher + "/" + item, { publisher, item, probe });
            }
            if (matches.size !== 1) throw Error();
            const candidate = [...matches.values()][0];
            const match = create ? await initialItem(candidate) : candidate;
            keep = discovered = match.probe;
            plan = { ...plan, publisher: match.publisher, item: match.item };
            report({ state: create ? "draft_created" : "draft_discovered", sessions: probes.length, matches: matches.size });
        } catch {
            if (stage === "create") {
                keep = [...matches.values()][0].probe;
                await keep.markHandoff();
                return finish({ state: "stopped", reason: "作成結果が不明です。再送せず既存一覧を確認してください。" });
            }
            if (create) return finish({ state: "dashboard_required", reason: "初回作成の対象または重複の有無を確認できません。" });
            return finish({ state: "dashboard_required", reason: "登録済み投稿者のドラフトを一意に確認できません。" });
        } finally {
            for (const probe of probes) if (probe !== keep) await probe.close();
        }
    }
    const publisherPath = root + "/" + plan.publisher;
    const itemRoot = publisherPath + "/" + plan.item;
    const itemPath = itemRoot + "/edit";
    const isDraftPage = (path) => path === itemPath || path.startsWith(itemPath + "/") || path === itemRoot + "/testcredentials";
    const tabs = discovered ? [{ id: discovered.id, url: await discovered.url() }] : await browser.tabs.list();
    const candidates = tabs.filter(({ url }) => {
        if (!url) return false;
        const address = new URL(url);
        if (address.origin !== origin) return false;
        const path = normalizePath(address);
        return path === publisherPath || isDraftPage(path);
    });
    if (candidates.length === 0) {
        const ownerTabs = tabs.filter(({ url }) => {
            if (!url) return false;
            const address = new URL(url);
            if (address.origin === origin) return normalizePath(address) === root + "/register";
            if (address.origin !== "https://accounts.google.com") return false;
            const next = address.searchParams.get("continue");
            return next && next.startsWith(origin + root);
        });
        if (ownerTabs.length === 1) {
            const ownerTab = await browser.tabs.get(ownerTabs[0].id);
            await ownerTab.markHandoff();
            await finish({ state: "owner_action", stage: "account" });
            return ownerTab.requestUserTakeover(new URL(ownerTabs[0].url).origin === origin ? "other" : "authentication");
        }
    }
    if (candidates.length !== 1) {
        return finish({ state: "dashboard_required", reason: "対象の登録済み投稿者のタブを1つ開いてください。" });
    }

    const tab = discovered || await browser.tabs.get(candidates[0].id);
    const p = tab.playwright;
    const role = (r, name) => p.getByRole(r, { name, exact: true });
    const link = (name) => role("link", name);
    const button = (name) => role("button", name);
    class DraftCheckError extends Error {}
    const need = (ok, message) => { if (!ok) throw new DraftCheckError(message); };
    const snapshot = () => p.domSnapshot();
    const inspect = async (section) => {
        const view = section === "instructions" ? "" : await snapshot();
        if (/警告|注意が必要/.test(view)) issues.push(section + ".warning");
        if (/エラー|公開できません|送信できません|修正してください|必須項目が未入力/.test(view)) issues.push(section + ".error");
        if (await p.getByRole("alert").filter({ visible: true }).count()) issues.push(section + ".alert");
        if (await p.locator('[aria-invalid="true"], :invalid:is(input,textarea,select)').filter({ visible: true }).count())
            issues.push(section + ".invalid");
        if (await p.getByRole("textbox", { name: /[*＊]$/ }).filter({ visible: true })
            .evaluateAll((fields) => fields.some((el) => !el.value.trim()))) issues.push(section + ".required");
        pages.push(section);
    };
    const draftStatus = p.getByText(/ステータス:\s*ドラフト\s*ID:/);
    const checkDraft = async () => {
        const url = new URL(await tab.url());
        const path = normalizePath(url);
        need(url.origin === origin && isDraftPage(path),
            "対象投稿者・アイテムのダッシュボードを確認してください。");
        await role("heading", listingName).waitFor(timeout);
        await draftStatus.waitFor(timeout);
        need((await draftStatus.innerText(timeout)).includes(plan.item), "ドラフトの ID が一致しません。");
    };
    const page = async (label, title) => {
        await checkDraft();
        await link(label).click(timeout);
        if (title) await role("heading", title).waitFor(timeout);
        await checkDraft();
    };
    const revision = async () => {
        const href = await link("main.crx").getAttribute("href", timeout);
        const path = new URL(href, origin);
        const match = path.pathname.match(/^\/webstore\/download\/([a-p]{32})\/revision\/__DRAFT\/package\/main\/crx\/(\d+)$/);
        need(path.origin === origin && match?.[1] === plan.item, "ドラフト CRX のリビジョンを読み取れません。");
        return match[2];
    };

    try {
        if (!create) {
            const current = new URL(await tab.url());
            const listingUrl = new URL(publisherPath, origin);
            const accountPrefix = current.pathname.match(/^\/u\/\d+(?=\/)/)?.[0] ?? "";
            listingUrl.pathname = accountPrefix + publisherPath;
            if (normalizePath(current) !== publisherPath) await tab.goto(listingUrl.href);
            await role("heading", "アイテム").waitFor(timeout);
            // Match the actual link destination as well as the listing name and status.
            const itemLinks = p.getByRole("link", { name: itemName });
            need(await itemLinks.count() === 1, "アイテム一覧で対象名を一意に確認できません。");
            const itemLink = itemLinks.first();
            const href = new URL(await itemLink.getAttribute("href", timeout), origin);
            need(href.origin === origin && normalizePath(href) === itemPath, "一覧のアイテム ID が一致しません。");
            need(await p.getByRole("row").filter({ has: itemLinks, hasText: "ドラフト" }).count() === 1, "既存の未公開ドラフトが必要です。");
            await itemLink.click(timeout);
        }
        await checkDraft();

        const language = role("combobox", "言語");
        const lexicon = { ja: "日本語 – ja （デフォルト）", en: "英語 – en" };
        const selectLanguage = async (locale) => {
            if (!(await language.innerText(timeout)).includes(lexicon[locale])) {
                await language.click(timeout);
                await role("option", lexicon[locale]).click(timeout);
            }
            await p.getByText(locale === "ja" ? "日本語 – ja" : "英語 – en", { exact: true })
                .filter({ visible: true }).first().waitFor(timeout);
        };
        if (automatic) {
            await page("ストアの掲載情報", "ストアの掲載情報");
            for (const locale of ["ja", "en"]) {
                await selectLanguage(locale);
                await p.getByText(plan.listing[locale].summary, { exact: true }).waitFor(timeout);
            }
        }
        stage = "upload";
        await page("パッケージ", "パッケージ");
        if (!create) {
            previousRevision = await revision();
            if (plan.resumeRevision !== null) {
                need(previousRevision === plan.resumeRevision, "保存済みのアップロード結果とリビジョンが一致しません。");
            } else {
                report({ state: "upload_starting", previousRevision });
                await agent.documentation.get("file-uploads");
                await button("新しいパッケージをアップロード").click(timeout);
                const [chooser] = await Promise.all([
                    p.waitForEvent("filechooser", timeout), button("ファイルを選択").click(timeout),
                ]);
                await chooser.setFiles([plan.package.archive]);
                // A successful upload returned to Listing during the live trial.
                await role("heading", "ストアの掲載情報").waitFor({ timeout: 60000 });
                await page("パッケージ", "パッケージ");
            }
        }
        uploadedRevision = await revision();
        await role("cell", plan.package.version).waitFor(timeout);
        // The download URL can retain its number even across version changes.
        // Always compare current contents, including when resuming without an upload.
        stage = "package_comparison";
        {
            const [download] = await Promise.all([
                p.waitForEvent("download", timeout), link("main.crx").click(timeout),
            ]);
            const archive = await download.path({ timeout: 20000 });
            need(archive, "既存 CRX のダウンロードを確認できません。");
            need(/^http:\/\/127\.0\.0\.1:\d+\/$/.test(plan.comparisonUrl), "ローカルの CRX 照合を開始できません。");
            const comparison = await browser.tabs.new();
            try {
                await comparison.goto(plan.comparisonUrl);
                need(await comparison.url() === plan.comparisonUrl, "ローカル照合ページが一致しません。");
                const form = comparison.playwright;
                const [input] = await Promise.all([
                    form.waitForEvent("filechooser", timeout), form.locator('input[type="file"]').click(timeout),
                ]);
                await input.setFiles([archive]);
                await form.getByRole("button", { name: "Compare package", exact: true }).click(timeout);
                const result = form.getByRole("status");
                await form.getByText(/^(Package matched|Package comparison failed)$/).waitFor({ timeout: 30000 });
                need(await result.innerText(timeout) === "Package matched", "ドラフト CRX の内容照合に失敗しました。");
            } finally {
                await comparison.close();
            }
            await checkDraft();
            need(await revision() === uploadedRevision, "CRX 照合後にドラフトのリビジョンが変わっています。");
        }
        report({ state: "package_verified", revision: uploadedRevision, version: plan.package.version });

        stage = "listing";
        const description = p.getByRole("textbox", { name: /^説明/ });
        const value = (locator) => locator.evaluate((el) => el.value);
        const save = async (locale) => {
            await checkDraft();
            const saveButton = button("下書きとして保存する");
            if (await saveButton.isEnabled()) {
                await saveButton.click(timeout);
                await p.getByText("アイテムが保存されました。", { exact: true }).waitFor(timeout);
                saved.push(locale);
            }
        };
        const addImage = async (label, target, file, key) => {
            await checkDraft();
            const drop = p.getByRole("button", { name: label });
            need(await drop.count() === 1, "画像の追加先が特定できません。");
            await agent.documentation.get("file-uploads");
            const [chooser] = await Promise.all([p.waitForEvent("filechooser", timeout), drop.click(timeout)]);
            await chooser.setFiles([file]);
            await role("img", target).waitFor({ timeout: 30000 });
            imagesAdded.push(key);
        };
        const syncImages = async (locale) => {
            const images = plan.images;
            if (!images) return;
            for (const [key, name, label] of [
                ["icon", "ショップ アイコン", /^ショップ アイコン\s*\*?\s*ここに画像をドロップ$/],
                ["promo", "プロモーション タイル（小）", /^プロモーション タイル（小）\s*ここに画像をドロップ$/],
            ]) {
                if (images[key] && await role("img", name).count() === 0)
                    await addImage(label, name, images[key], key);
            }
            const count = await p.getByRole("img", { name: /^スクリーンショット \d+$/ }).count();
            for (let i = count; i < images[locale].length; i++) {
                await addImage(/^ローカライズ版スクリーンショット\s*\*?\s*ここに画像をドロップ$/,
                    "スクリーンショット " + (i + 1), images[locale][i], locale + (i + 1));
            }
        };
        await page("ストアの掲載情報", "ストアの掲載情報");
        for (const locale of ["ja", "en"]) {
            await selectLanguage(locale);
            const entry = plan.listing[locale];
            await p.getByText(entry.summary, { exact: true }).waitFor(timeout);
            const priorImages = imagesAdded.length;
            await syncImages(locale);
            need(await p.getByRole("img", { name: /^スクリーンショット \d+$/ }).count() === entry.screenshotCount,
                locale + " の既存スクリーンショット枚数が入力案と異なります。");
            if (await value(description) !== entry.description) await description.fill(entry.description, timeout);
            const category = role("combobox", "カテゴリ");
            if (locale === "ja" && !(await category.innerText(timeout)).includes("アート＆デザイン")) {
                await category.click(timeout);
                await role("option", "アート＆デザイン").click(timeout);
            }
            await save(locale);
            need(imagesAdded.length === priorImages || saved.includes(locale), "画像の保存を確認できません。");
        }

        stage = "readback";
        await page("プライバシー", "プライバシー");
        const checks = [
            ["単一用途の説明", plan.privacy.purpose],
            ["プライバシー ポリシーの URL", plan.privacy.policy],
            ...Object.entries(plan.privacy.justifications)
                .filter(([key]) => key !== "optional_host_permissions")
                .map(([key, expected]) => [key + " が必要な理由", expected]),
        ];

        const dataLabels = {
            "Personally identifiable information": "個人を特定できる情報",
            "Health information": "健康に関する情報",
            "Financial and payment information": "財務状況や支払いに関する情報",
            "Authentication information": "認証に関する情報",
            "Personal communications": "個人的コミュニケーション",
            Location: "位置情報", "User activity": "ユーザーのアクティビティ",
            "Website content": "ウェブサイトのコンテンツ", "Web history": "ウェブ履歴",
        };
        const checked = (locator) => locator.evaluate((el) => el.checked ?? el.getAttribute("aria-checked") === "true");
        const privacyFields = async (apply) => {
            let changed = false;
            const textboxes = p.getByRole("textbox");
            for (const [name, expected] of checks) {
                const field = textboxes.and(p.getByLabel(new RegExp("^" + name)));
                if (await field.count() === 1 && await value(field) === expected) continue;
                if (!apply) { differences.push(name); continue; }
                need(await field.count() === 1, "プライバシーの入力欄を確認できません。");
                await checkDraft();
                await field.fill(expected, timeout);
                need(await value(field) === expected, "申告文を入力できません。");
                changed = true;
            }
            for (const [key, label] of Object.entries(dataLabels)) {
                const field = role("checkbox", label);
                const expected = plan.privacy.selected.includes(key);
                if (await field.count() === 1 && await checked(field) === expected) continue;
                if (!apply) { differences.push(label); continue; }
                need(await field.count() === 1, "データの取扱い欄を確認できません。");
                await checkDraft();
                await field.click(timeout);
                need(await checked(field) === expected, "データの取扱いを選択できません。");
                changed = true;
            }
            return changed;
        };
        if (plan.applyPrivacy && await privacyFields(true)) {
            await save("privacy");
            need(saved.includes("privacy"), "申告の保存を確認できません。");
            await tab.reload();
            await role("heading", "プライバシー").waitFor(timeout);
            await checkDraft();
        }
        await privacyFields(false);
        const certifications = await p.getByRole("checkbox", { name: /^私は/ }).evaluateAll(
            (elements) => elements.length === 3 && elements.every((el) => el.checked ?? el.getAttribute("aria-checked") === "true"));
        if (!certifications) differences.push("本人によるデータ使用の宣誓");
        await inspect("privacy");
        await page("販売地域", "販売地域");
        const regionState = async () => {
            const region = await snapshot();
            if (/checkbox "すべての地域" \[checked\]/.test(region)
                || /option "すべての地域" \[selected\]/.test(region)) return true;
            const option = role("option", "すべての地域");
            if (await option.count() === 1) {
                const selected = await option.getAttribute("aria-selected", timeout);
                if (selected === "true" || selected === "false") return selected === "true";
            }
            const ax = await tab.getAXState({ emit: false, disableDiffing: true });
            if (/\(selected\) すべての地域\s*$/m.test(ax)) return true;
            return null;
        };
        const distributionFields = async (apply) => {
            let changed = false;
            for (const label of ["料金なし", "公開"]) {
                const field = role("radio", label);
                if (await checked(field)) continue;
                if (!apply) { differences.push(label); continue; }
                await checkDraft();
                await field.click(timeout);
                need(await checked(field), "料金または公開範囲を選択できません。");
                changed = true;
            }
            const all = await regionState();
            if (all !== true) {
                if (!apply) differences.push("すべての地域");
                else {
                    need(all === false, "販売地域の選択状態が不明です。");
                    await checkDraft();
                    await role("option", "すべての地域").click(timeout);
                    need(await regionState() === true, "全地域の選択を確認できません。");
                    changed = true;
                }
            }
            return changed;
        };
        if (plan.distribution) {
            const { price, visibility, regions } = plan.distribution;
            need(price === "free" && visibility === "public" && regions === "all", "未対応の配布設定です。");
            if (await distributionFields(true)) {
                await save("distribution");
                need(saved.includes("distribution"), "配布設定の保存を確認できません。");
                await tab.reload();
                await role("heading", "販売地域").waitFor(timeout);
                await checkDraft();
            }
        }
        await distributionFields(false);
        await inspect("distribution");
        await page("テスト手順", "テスト手順");
        await inspect("instructions");
        await page("パッケージ", "パッケージ");
        need(await revision() === uploadedRevision, "読み戻したパッケージのリビジョンが変わっています。");
        await role("cell", plan.package.version).waitFor(timeout);
        await inspect("package");
        await page("ステータス", null);
        // Chrome keeps another copy of this message in a hidden tab panel.
        await p.getByText("このドラフトは公開されていません。", { exact: true })
            .filter({ visible: true }).waitFor(timeout);
        await inspect("status");
        await page("ストアの掲載情報", "ストアの掲載情報");
        await tab.reload();
        await checkDraft();
        for (const locale of ["ja", "en"]) {
            await selectLanguage(locale);
            await p.getByText(plan.listing[locale].summary, { exact: true }).waitFor(timeout);
            need(await p.getByRole("img", { name: /^スクリーンショット \d+$/ }).count() === plan.listing[locale].screenshotCount,
                locale + " の保存後の画像枚数が一致しません。");
            if (await role("img", "ショップ アイコン").count() !== 1) issues.push("listing_" + locale + ".icon");
            if (plan.images?.promo) need(await role("img", "プロモーション タイル（小）").count() === 1,
                "保存後のプロモーション画像がありません。");
            await inspect("listing_" + locale);
            need(await value(description) === plan.listing[locale].description, locale + " の保存後の説明が一致しません。");
        }
        need((await role("combobox", "カテゴリ").innerText(timeout)).includes("アート＆デザイン"), "保存後のカテゴリが一致しません。");
        stage = "preflight";
        // Observe only. Never open a submission dialog.
        const review = button("審査のため送信");
        if (await review.count() !== 1 || !await review.isVisible()) issues.push("listing_en.review_unknown");
        else if (!await review.isEnabled()) issues.push("listing_en.review_disabled");
        await tab.markDeliverable();
        return finish({ state: differences.length ? "draft_saved_with_differences" : "draft_verified",
            revision: uploadedRevision, version: plan.package.version, differences, submitted: false, published: false });
    } catch (error) {
        // Do not repeat the upload after an uncertain response. Read the revision first.
        const address = new URL(await tab.url());
        const path = normalizePath(address);
        if (address.origin === "https://accounts.google.com" || (address.origin === origin && path === root + "/register")) {
            await tab.markHandoff();
            await finish({ state: "owner_action", stage, revision: uploadedRevision });
            return tab.requestUserTakeover(address.origin === origin ? "other" : "authentication");
        }
        await tab.markHandoff();
        return finish({ state: "stopped", stage, revision: uploadedRevision,
            reason: error instanceof DraftCheckError ? error.message : "対象画面または保存結果を確認できません。画面の状態とリビジョンを確認してください。" });
    }
}
