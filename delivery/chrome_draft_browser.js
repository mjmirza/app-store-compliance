async function updateChromeDraft(cua, agent, plan, report) {
    const root = "/webstore/devconsole";
    const origin = "https://chrome.google.com";
    const normalizePath = (url) => url.pathname.replace(/^\/u\/\d+(?=\/)/, "").replace(/\/$/, "");
    const publisherPath = root + "/" + plan.publisher;
    const itemPath = publisherPath + "/" + plan.item + "/edit";
    const browser = await cua.getBrowser({ id: "iab" });
    const tabs = await browser.tabs.list();
    const candidates = tabs.filter(({ url }) => {
        if (!url) return false;
        const address = new URL(url);
        if (address.origin !== origin) return false;
        const path = normalizePath(address);
        return path === publisherPath || path === itemPath || path.startsWith(itemPath + "/");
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
            await ownerTab.requestUserTakeover(new URL(ownerTabs[0].url).origin === origin ? "other" : "authentication");
            return report({ state: "owner_action", stage: "account" });
        }
    }
    if (candidates.length !== 1) {
        return report({ state: "dashboard_required", reason: "対象の登録済み投稿者のタブを1つ開いてください。" });
    }

    const tab = await browser.tabs.get(candidates[0].id);
    const p = tab.playwright;
    const role = (r, name) => p.getByRole(r, { name, exact: true });
    const link = (name) => role("link", name);
    const button = (name) => role("button", name);
    class DraftCheckError extends Error {}
    const need = (ok, message) => { if (!ok) throw new DraftCheckError(message); };
    const timeout = { timeout: 12000 };
    const snapshot = () => p.domSnapshot();
    const listingName = plan.listing.ja.name;
    const draftStatus = p.getByText(/ステータス:\s*ドラフト\s*ID:/);
    const checkDraft = async () => {
        const url = new URL(await tab.url());
        const path = normalizePath(url);
        need(url.origin === origin && (path === itemPath || path.startsWith(itemPath + "/")),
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
    let stage = "account";
    let uploadedRevision;
    try {
        const current = new URL(await tab.url());
        const listingUrl = new URL(publisherPath, origin);
        const accountPrefix = current.pathname.match(/^\/u\/\d+(?=\/)/)?.[0] ?? "";
        listingUrl.pathname = accountPrefix + publisherPath;
        if (normalizePath(current) !== publisherPath) await tab.goto(listingUrl.href);
        await role("heading", "アイテム").waitFor(timeout);
        // Match the actual link destination as well as the listing name and status.
        const itemLinks = p.getByRole("link", { name: new RegExp("^" + listingName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + " バージョン ") });
        need(await itemLinks.count() === 1, "アイテム一覧で対象名を一意に確認できません。");
        const itemLink = itemLinks.first();
        const href = new URL(await itemLink.getAttribute("href", timeout), origin);
        need(href.origin === origin && normalizePath(href) === itemPath, "一覧のアイテム ID が一致しません。");
        need(await p.getByRole("row").filter({ has: itemLinks, hasText: "ドラフト" }).count() === 1, "既存の未公開ドラフトが必要です。");
        await itemLink.click(timeout);
        await checkDraft();

        stage = "upload";
        await page("パッケージ", "パッケージ");
        const before = await revision();
        if (plan.resumeRevision !== null) {
            need(before === plan.resumeRevision, "保存済みのアップロード結果とリビジョンが一致しません。");
        } else {
            report({ state: "upload_starting", previousRevision: before });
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
        const value = (locator) => locator.evaluate((el) => el.value);
        const save = async () => {
            await checkDraft();
            const saveButton = button("下書きとして保存する");
            if (await saveButton.isEnabled()) {
                await saveButton.click(timeout);
                await p.getByText("アイテムが保存されました。", { exact: true }).waitFor(timeout);
            }
        };
        await page("ストアの掲載情報", "ストアの掲載情報");
        for (const locale of ["ja", "en"]) {
            await selectLanguage(locale);
            const entry = plan.listing[locale];
            await p.getByText(entry.summary, { exact: true }).waitFor(timeout);
            need(await p.getByRole("img", { name: /^スクリーンショット \d+$/ }).count() === entry.screenshots.length,
                locale + " の既存スクリーンショット枚数が入力案と異なります。");
            if (await value(description) !== entry.description) await description.fill(entry.description, timeout);
            const category = role("combobox", "カテゴリ");
            if (locale === "ja" && !(await category.innerText(timeout)).includes("アート＆デザイン")) {
                await category.click(timeout);
                await role("option", "アート＆デザイン").click(timeout);
            }
            await save();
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
        const differences = [];
        const textboxes = p.getByRole("textbox");
        for (const [name, expected] of checks) {
            const field = textboxes.and(p.getByLabel(new RegExp("^" + name)));
            if (await field.count() !== 1 || await value(field) !== expected) differences.push(name);
        }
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
        for (const [key, label] of Object.entries(dataLabels)) {
            const field = role("checkbox", label);
            if (await field.count() !== 1 || await checked(field) !== plan.privacy.selected.includes(key)) differences.push(label);
        }
        const certifications = await p.getByRole("checkbox", { name: /^私は/ }).evaluateAll(
            (elements) => elements.length === 3 && elements.every((el) => el.checked ?? el.getAttribute("aria-checked") === "true"));
        if (!certifications) differences.push("本人によるデータ使用の宣誓");
        await page("販売地域", "販売地域");
        for (const label of ["料金なし", "公開"]) {
            if (!await checked(role("radio", label))) differences.push(label);
        }
        const region = await snapshot();
        if (!/checkbox "すべての地域" \[checked\]/.test(region)
                && !/option "すべての地域" \[selected\]/.test(region)) {
            // The custom region control is exposed as selected in the AX tree.
            const axTab = await cua.getTab(tab.id, { browser: "iab" });
            const ax = await axTab.getAXState({ emit: false, disableDiffing: true });
            if (!/\(selected\) すべての地域\s*$/m.test(ax)) differences.push("すべての地域");
        }
        await page("パッケージ", "パッケージ");
        need(await revision() === uploadedRevision, "読み戻したパッケージのリビジョンが変わっています。");
        await role("cell", plan.package.version).waitFor(timeout);
        await page("ステータス", null);
        await p.getByText("このドラフトは公開されていません。", { exact: true }).waitFor(timeout);
        await page("ストアの掲載情報", "ストアの掲載情報");
        await tab.reload();
        await checkDraft();
        for (const locale of ["ja", "en"]) {
            await selectLanguage(locale);
            need(await value(description) === plan.listing[locale].description, locale + " の保存後の説明が一致しません。");
        }
        need((await role("combobox", "カテゴリ").innerText(timeout)).includes("アート＆デザイン"), "保存後のカテゴリが一致しません。");
        await tab.markDeliverable();
        return report({ state: differences.length ? "draft_saved_with_differences" : "draft_verified",
            revision: uploadedRevision, version: plan.package.version, differences, submitted: false, published: false });
    } catch (error) {
        // Do not repeat the upload after an uncertain response. Read the revision first.
        const address = new URL(await tab.url());
        const path = normalizePath(address);
        if (address.origin === "https://accounts.google.com" || (address.origin === origin && path === root + "/register")) {
            await tab.markHandoff();
            await tab.requestUserTakeover(address.origin === origin ? "other" : "authentication");
            return report({ state: "owner_action", stage, revision: uploadedRevision });
        }
        await tab.markHandoff();
        return report({ state: "stopped", stage, revision: uploadedRevision,
            reason: error instanceof DraftCheckError ? error.message : "対象画面または保存結果を確認できません。画面の状態とリビジョンを確認してください。" });
    }
}
