// Standalone Playwright adapter for the same draft-only flow used in the in-app browser.
const fs = require("node:fs");
const updateChromeDraft = require("./chrome_draft_browser.js");

function makeBrowser(context, notify) {
    let first = true;
    return { dedicatedProfile: true, tabs: { new: async () => {
        const page = (first && context.pages()[0]) || await context.newPage();
        first = false;
        const snapshot = () => page.locator("body").ariaSnapshot();
        return {
            id: "dedicated",
            url: () => page.url(),
            goto: url => page.goto(url, { waitUntil: "domcontentloaded" }),
            reload: () => page.reload({ waitUntil: "domcontentloaded" }),
            close: () => page.close(),
            markDeliverable: async () => {},
            markHandoff: async () => {},
            requestUserTakeover: async () => notify("owner_action"),
            getAXState: snapshot,
            playwright: {
                domSnapshot: snapshot,
                getByRole: page.getByRole.bind(page),
                getByLabel: page.getByLabel.bind(page),
                getByText: page.getByText.bind(page),
                locator: page.locator.bind(page),
                waitForEvent: page.waitForEvent.bind(page),
            },
            awaitAccount: async () => {
                const signedIn = url => url.origin === "https://chrome.google.com"
                    && /^\/(?:u\/\d+\/)?webstore\/devconsole\/[a-f0-9-]{36}\/?$/.test(url.pathname);
                if (signedIn(new URL(page.url()))) return;
                const account = new URL(page.url());
                if (!["https://accounts.google.com", "https://chrome.google.com"].includes(account.origin)) throw Error();
                if (account.origin === "https://chrome.google.com") {
                    await page.waitForURL(url => signedIn(url) || url.origin === "https://accounts.google.com"
                        || url.pathname.endsWith("/register"), { timeout: 30000, waitUntil: "domcontentloaded" });
                    if (signedIn(new URL(page.url()))) return;
                }
                if (new URL(page.url()).origin === "https://accounts.google.com" || new URL(page.url()).pathname.endsWith("/register")) {
                    notify("authentication");
                    await page.bringToFront();
                }
                await page.waitForURL(signedIn, { timeout: 1800000, waitUntil: "domcontentloaded" });
                notify("authenticated");
            },
        };
    } } };
}

async function main() {
    const plan = JSON.parse(fs.readFileSync(0, "utf8"));
    if (plan.publisher !== null || plan.item !== null || plan.resumeRevision !== null) throw Error();
    const { chromium } = require(process.argv[2]);
    const context = await chromium.launchPersistentContext(process.argv[3], {
        channel: "chrome", headless: false, locale: "ja-JP", acceptDownloads: true,
        chromiumSandbox: true, viewport: null,
    });
    let waiting = false;
    const notify = state => {
        if (state === "authentication" || state === "owner_action") {
            waiting = true;
            console.error("本人確認待ち。専用 Chrome で登録済みのアカウントにログインしてください。");
        } else if (state === "authenticated") waiting = false;
    };
    process.exitCode = 1;
    try {
        const browser = makeBrowser(context, notify);
        const agent = { documentation: { get: async () => {} } };
        await updateChromeDraft({ getBrowser: async () => browser }, agent, plan, outcome => {
            if (outcome.state === "draft_verified" && outcome.preflight === "passed" && outcome.evidence === "saved")
                process.exitCode = 0;
            if (["draft_discovered", "upload_starting", "package_verified", "draft_verified"].includes(outcome.state))
                console.error(outcome.state);
        });
    } finally {
        if (waiting) process.exitCode = 2;
        await context.close();
    }
}

module.exports = { makeBrowser };
if (require.main === module) {
    process.exitCode = 3;
    main().catch(() => console.error("Chrome の処理が停止しました。自動再送は行いません。"));
}
