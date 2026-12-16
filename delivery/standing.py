"""The owner's standing approval for sending an app's versions to App Review without approving each one.

It is off until the owner grants it, covers one app on one Apple platform, and never covers publishing. Everything here
fails closed: a term that changed, a check that is not passed or a store value that cannot be compared sends the release
back to the ordinary approval of that exact version."""
from workflow import REVIEW_REJECTED

# Terms that must stay what they were when the owner granted the approval.
TERMS = {"bundle": "Bundle ID", "store_id": "ストアのアプリID", "price": "価格", "regions": "配信地域",
         "region_scope": "配信範囲", "region_excludes": "除外する地域", "purchases": "アプリ内課金", "publication": "公開方式"}
# Checks that may stay open: publication comes after the review, and TestFlight testers are not needed to submit.
MAY_STAY_OPEN = ("publication", "testers")
STATEMENT = (
    "このアプリの今後の版を、版ごとの承認なしでApp Storeの審査に送信することを許可します。",
    "掲載文・画像・申告の内容を私が読まないまま送信されることがあります。",
    "送信するのは、全点検に合格し、下の条件が変わっておらず、ストア側の価格と配信地域も条件どおりのときだけです。",
    "差し戻された版の再送信と、一般公開（リリース）は含みません。どちらも私がその都度承認します。",
    "取り消すまで有効です。",
)
# ISO 3166-1 alpha-2 followed by alpha-3: releases name regions with two letters, App Store Connect with three.
ISO3 = {pair[:2]: pair[2:] for pair in (
    "ADAND AEARE AFAFG AGATG AIAIA ALALB AMARM AOAGO AQATA ARARG ASASM ATAUT AUAUS AWABW AXALA AZAZE BABIH BBBRB "
    "BDBGD BEBEL BFBFA BGBGR BHBHR BIBDI BJBEN BLBLM BMBMU BNBRN BOBOL BQBES BRBRA BSBHS BTBTN BVBVT BWBWA BYBLR "
    "BZBLZ CACAN CCCCK CDCOD CFCAF CGCOG CHCHE CICIV CKCOK CLCHL CMCMR CNCHN COCOL CRCRI CUCUB CVCPV CWCUW CXCXR "
    "CYCYP CZCZE DEDEU DJDJI DKDNK DMDMA DODOM DZDZA ECECU EEEST EGEGY EHESH ERERI ESESP ETETH FIFIN FJFJI FKFLK "
    "FMFSM FOFRO FRFRA GAGAB GBGBR GDGRD GEGEO GFGUF GGGGY GHGHA GIGIB GLGRL GMGMB GNGIN GPGLP GQGNQ GRGRC GSSGS "
    "GTGTM GUGUM GWGNB GYGUY HKHKG HMHMD HNHND HRHRV HTHTI HUHUN IDIDN IEIRL ILISR IMIMN ININD IOIOT IQIRQ IRIRN "
    "ISISL ITITA JEJEY JMJAM JOJOR JPJPN KEKEN KGKGZ KHKHM KIKIR KMCOM KNKNA KPPRK KRKOR KWKWT KYCYM KZKAZ LALAO "
    "LBLBN LCLCA LILIE LKLKA LRLBR LSLSO LTLTU LULUX LVLVA LYLBY MAMAR MCMCO MDMDA MEMNE MFMAF MGMDG MHMHL MKMKD "
    "MLMLI MMMMR MNMNG MOMAC MPMNP MQMTQ MRMRT MSMSR MTMLT MUMUS MVMDV MWMWI MXMEX MYMYS MZMOZ NANAM NCNCL NENER "
    "NFNFK NGNGA NINIC NLNLD NONOR NPNPL NRNRU NUNIU NZNZL OMOMN PAPAN PEPER PFPYF PGPNG PHPHL PKPAK PLPOL PMSPM "
    "PNPCN PRPRI PSPSE PTPRT PWPLW PYPRY QAQAT REREU ROROU RSSRB RURUS RWRWA SASAU SBSLB SCSYC SDSDN SESWE SGSGP "
    "SHSHN SISVN SJSJM SKSVK SLSLE SMSMR SNSEN SOSOM SRSUR SSSSD STSTP SVSLV SXSXM SYSYR SZSWZ TCTCA TDTCD TFATF "
    "TGTGO THTHA TJTJK TKTKL TLTLS TMTKM TNTUN TOTON TRTUR TTTTO TVTUV TWTWN TZTZA UAUKR UGUGA UMUMI USUSA UYURY "
    "UZUZB VAVAT VCVCT VEVEN VGVGB VIVIR VNVNM VUVUT WFWLF WSWSM YEYEM YTMYT ZAZAF ZMZMB ZWZWE "
).split()}


def setting_id(release):
    return f"standing_approval:{release['app']}:{release['platform']}"


def terms(target, release):
    """What the approval is bound to. An unset value is kept as None, so setting it later counts as a change."""
    values = {**release, "bundle": target.get("bundle"), "store_id": target.get("store_id")}
    found = {key: values.get(key) or (False if key == "purchases" and values.get(key) is False else None) for key in TERMS}
    for key in ("regions", "region_excludes"):
        found[key] = sorted(found[key]) if found[key] else None
    return found


def cannot_grant(target, release):
    """Why this release's terms cannot carry a standing approval, or None."""
    if release["platform"] not in ("ios", "macos") or release["track"] != "production":
        return "事前承認は、App Storeの製品版だけで使えます（Google Playの審査送信は公式画面で行います）。"
    if release.get("publication") != "manual":
        return ("公開方式が「手動」の版だけで使えます。「自動」では審査に通った時点で公開され、公開まで承認したことになるためです。")
    values = terms(target, release)
    missing = [TERMS[key] for key in ("bundle", "store_id", "price") if not values[key]]
    if not values["regions"] and not values["region_scope"]:
        missing.append("配信地域")
    if values["purchases"] is None:
        missing.append(TERMS["purchases"])
    return f"先に決める項目があります: {'、'.join(missing)}" if missing else None


def store_mismatch(release, operation):
    """Why the live price and territories do not match the registered terms, or None when they do."""
    live, schedule = operation.get("store_territories"), operation.get("store_price_schedule")
    if not live or not schedule:
        return "ストアの価格と配信地域を読み戻せていません。"
    codes = release.get("region_excludes") or [] if release.get("region_scope") else release.get("regions") or []
    if any(code not in ISO3 for code in codes):
        return "配信地域のコードをストアの地域と対応づけられません。"
    named = {ISO3[code] for code in codes}
    if release.get("region_scope"):
        if named & set(live):
            return "除外するはずの地域が、ストアで配信対象になっています。"
    elif named != set(live):
        return "ストアの配信地域が、登録した地域と一致しません。"
    price = str(release.get("price") or "").strip()
    rows = schedule["prices"]
    if price.lower() == "free":
        same = all(float(row["price"]) == 0 for row in rows)
    else:
        currency, _, amount = price.partition(" ")
        rows = [row for row in rows if row["territory"] == schedule["base_territory"]]
        try:
            same = all(row["currency"] == currency and float(row["price"]) == float(amount) for row in rows)
        except ValueError:
            same = False
    return None if rows and same else "ストアの価格が、登録した価格と一致しません。"


def refusals(saved, target, release, state, remote, operation, rejected_before, draft):
    """Every reason the standing approval does not cover this submission; an empty list means it does.
    `draft` is the record of the last listing draft saved for the current listing, or None."""
    found = []
    if problem := cannot_grant(target, release):
        found.append(problem)
    changed = [TERMS[key] for key, value in terms(target, release).items() if saved["terms"].get(key) != value]
    if changed:
        found.append(f"事前承認のあとに変わった条件があります: {'、'.join(changed)}")
    still_open = [item["name"] for item in state["checks"] if item["state"] != "pass" and item["name"] not in MAY_STAY_OPEN]
    if still_open:
        found.append(f"合格していない点検があります: {'、'.join(still_open)}")
    if rejected_before or remote.get("state") in REVIEW_REJECTED:
        found.append("差し戻されたことのある版です。")
    if draft is None:
        found.append("今の掲載内容をストアの下書きへ反映した記録がありません。")
    elif draft.get("required"):
        found.append(f"ストアの下書きに反映できていない必須項目があります: {'、'.join(draft['required'])}")
    if problem := store_mismatch(release, operation):
        found.append(problem)
    return found
