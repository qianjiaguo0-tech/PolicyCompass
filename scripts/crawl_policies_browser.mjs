import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const root = path.resolve(__dirname, '..');

function resolvePackageJson() {
  const candidates = [
    path.join(root, 'frontend', 'package.json'),
    path.join(root, 'package.json'),
    path.join(__dirname, '..', 'frontend', 'package.json'),
    path.join(__dirname, '..', 'package.json'),
  ];

  const found = candidates.find((file) => fs.existsSync(file));
  if (!found) {
    throw new Error(`Cannot find package.json. Tried: ${candidates.join(', ')}`);
  }

  return found;
}

const require = createRequire(resolvePackageJson());
const { chromium } = require('playwright');

const defaultConfig = path.join(root, 'data', 'policy_sources.json');
const defaultOutput = path.join(root, 'data', 'policies', 'crawled_policies.jsonl');

const localBrowserPaths = [
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
];

const noiseWords = [
  '首页',
  '网站地图',
  '联系我们',
  '登录',
  '注册',
  '搜索',
  '无障碍',
  '手机版',
  '返回顶部',
  '上一页',
  '下一页',
];

const detailRejectKeywords = [
  '文件下载',
  '附件下载',
  '立法工作计划',
  '重大行政决策',
  '事项目录',
  '行政处罚',
  '人事任免',
  '土地征收',
  '工程建设',
  '采购',
  '招标',
  '中标',
  '统计公报',
  '政策解读',
  '名单公示',
  '结果公示',
];

const nonBlockingRejectKeywords = new Set([
  '文件下载',
  '附件下载',
]);

const applicationPatterns = [
  /(申报|申请|申领|办理|兑现|征集|组织申报|开始申报|项目申报)/,
  /(申报|申请|申领|办理|兑现|征集|组织|开展).{0,50}(项目|专项|资金|基金|经费|补贴|补助|奖补|奖励|资助|认定|入库|兑现)/,
  /(专项|项目|计划|政策|补贴|补助).{0,50}(申报|申请|申领|办理|兑现|资金|基金|经费|补助|补贴|奖补|奖励|资助)/,
  /(资金|基金|经费|补助|补贴|奖补|奖励|资助|贴息).{0,50}(申报|申请|申领|办理|兑现|项目|计划|专项|支持)/,
  /(高新技术企业|科技型中小企业|专精特新|创新型中小企业).{0,50}(认定|申报|培育|奖励|补助|补贴|资助|入库)/,
  /(揭榜挂帅|试点示范|创新创业|人才|高校毕业生|就业见习|社保补贴).{0,50}(申报|申请|申领|征集|项目|计划|资金|补助|补贴|奖励)/,
];

const applyAnchorPatterns = [
  /(申报|申请|申领|办理|兑现|服务|入口|系统|平台|登录|渝快办|惠企|政策兑现|人才补贴|补贴补助)/,
];

const attachmentPattern = /\.(pdf|doc|docx|xls|xlsx|zip|rar)(\?.*)?$/i;
const rawUrlPattern = /https?:\/\/[^\s，。；、)）】》"'<>]+/gi;

function parseArgs() {
  const args = {
    config: defaultConfig,
    output: defaultOutput,
    maxPerSource: 20,
    minTextLength: 80,
    headful: false,
    broad: false,
    noSearch: false,
  };

  for (let index = 2; index < process.argv.length; index += 1) {
    const arg = process.argv[index];

    if (arg === '--config') {
      args.config = path.resolve(process.argv[++index]);
    } else if (arg === '--output') {
      args.output = path.resolve(process.argv[++index]);
    } else if (arg === '--max-per-source') {
      args.maxPerSource = Number(process.argv[++index]);
    } else if (arg === '--min-text-length') {
      args.minTextLength = Number(process.argv[++index]);
    } else if (arg === '--headful') {
      args.headful = true;
    } else if (arg === '--broad') {
      args.broad = true;
    } else if (arg === '--no-search') {
      args.noSearch = true;
    } else if (arg === '--help' || arg === '-h') {
      console.log(`Usage:
  node scripts/crawl_policies_browser.mjs [--max-per-source 20] [--headful] [--broad] [--no-search]

Options:
  --config PATH           Source config JSON. Default: data/policy_sources.json
  --output PATH           Output JSONL. Default: data/policies/crawled_policies.jsonl
  --max-per-source NUM    Max detail pages per configured source.
  --min-text-length NUM   Min extracted text length before saving. Default: 80
  --broad                 Save broad policy candidates for later LLM filtering.
  --no-search             Do not use Bing search_queries, only crawl start_urls.
  --headful               Show browser window while crawling.
`);
      process.exit(0);
    }
  }

  return args;
}

function normalizeText(value) {
  return String(value || '').replace(/\s+/g, ' ').trim();
}

function uniqBy(items, keyFn) {
  const seen = new Set();
  const output = [];

  for (const item of items) {
    const key = keyFn(item);
    if (!key || seen.has(key)) continue;

    seen.add(key);
    output.push(item);
  }

  return output;
}

function makePolicyId(url) {
  return `pol_${crypto.createHash('sha1').update(url).digest('hex').slice(0, 28)}`;
}

function getRejectKeywords(source, { includeNonBlocking = true } = {}) {
  const all = [
    ...detailRejectKeywords,
    ...(source.exclude_keywords || []),
  ];

  if (includeNonBlocking) return all;

  return all.filter((keyword) => !nonBlockingRejectKeywords.has(keyword));
}

function isRejectedPolicyText(text, source, options = {}) {
  return getRejectKeywords(source, options).some((keyword) => text.includes(keyword));
}

function isApplicationPolicyText(text, source) {
  if (isRejectedPolicyText(text, source, { includeNonBlocking: false })) {
    return false;
  }

  return applicationPatterns.some((pattern) => pattern.test(text));
}

function isBadExtractedTitle(title) {
  return /^(文件下载|附件下载|相关下载|下载|正文|内容|详细内容)$/.test(normalizeText(title));
}

function hostAllowed(hostname, source, domainsKey = 'allowed_domains') {
  const domains = source[domainsKey] || [];
  if (!domains.length) return true;

  return domains.some((domain) => hostname === domain || hostname.endsWith(`.${domain}`));
}

function allowedUrl(url, source) {
  try {
    const parsed = new URL(url);

    if (!['http:', 'https:'].includes(parsed.protocol)) return false;
    if (!hostAllowed(parsed.hostname, source, 'allowed_domains')) return false;
    if (attachmentPattern.test(parsed.pathname)) return false;

    return true;
  } catch {
    return false;
  }
}

function allowedApplyUrl(url, source) {
  try {
    const parsed = new URL(url);

    if (!['http:', 'https:'].includes(parsed.protocol)) return false;
    if (hostAllowed(parsed.hostname, source, 'allowed_domains')) return true;

    return hostAllowed(parsed.hostname, source, 'apply_domains');
  } catch {
    return false;
  }
}

function buildSearchUrls(source) {
  return (source.search_queries || []).map((query) => {
    return `https://www.bing.com/search?q=${encodeURIComponent(query)}`;
  });
}

function decodeBingBase64Url(value) {
  try {
    let raw = value;

    if (raw.startsWith('a1')) {
      raw = raw.slice(2);
    }

    raw = raw.replace(/-/g, '+').replace(/_/g, '/');

    while (raw.length % 4) {
      raw += '=';
    }

    const decoded = Buffer.from(raw, 'base64').toString('utf8');

    if (/^https?:\/\//i.test(decoded)) {
      return decoded;
    }

    return null;
  } catch {
    return null;
  }
}

function unwrapBingUrl(href) {
  try {
    const parsed = new URL(href);

    const directUrl = parsed.searchParams.get('url');
    if (directUrl && /^https?:\/\//i.test(directUrl)) {
      return directUrl;
    }

    const u = parsed.searchParams.get('u');
    if (u) {
      if (/^https?:\/\//i.test(u)) {
        return u;
      }

      const decoded = decodeBingBase64Url(u);
      if (decoded) return decoded;
    }

    return href;
  } catch {
    return href;
  }
}

function looksLikePolicyLink(text, url, source) {
  const title = normalizeText(text);

  if (title.length < 6 || title.length > 220) return false;
  if (noiseWords.some((word) => title.includes(word))) return false;

  const combined = `${title} ${url}`;

  if (isRejectedPolicyText(combined, source)) return false;

  const includeKeywords = source.include_keywords || [];

  if (!includeKeywords.length) {
    return true;
  }

  return (
    includeKeywords.some((keyword) => combined.includes(keyword)) ||
    applicationPatterns.some((pattern) => pattern.test(combined))
  );
}

function inferPolicyType(text) {
  if (/(基金|经费)/.test(text)) return '基金经费';
  if (/(项目|专项|计划|揭榜挂帅)/.test(text)) return '项目申报';
  if (/(补贴|补助|奖补|奖励|资金|扶持资金|资助|贴息|政策兑现)/.test(text)) return '资金补贴';
  if (/(认定|备案|评价|入库|高新技术企业|专精特新|创新型中小企业)/.test(text)) return '资质认定';
  if (/(贷款|融资|担保|贴息)/.test(text)) return '融资支持';
  if (/(场景|揭榜挂帅|试点|示范)/.test(text)) return '场景开放';

  return null;
}

function inferSupportDomain(text) {
  if (/(人工智能|算力|大模型|智能)/.test(text)) return '人工智能';
  if (/(科技|研发|高新技术|创新)/.test(text)) return '科技';
  if (/(工业|制造|技改|数字化|软件|经信)/.test(text)) return '工业';
  if (/(人才|博士|硕士|高校毕业生|就业|见习|工程师)/.test(text)) return '人才/就业';
  if (/(金融|融资|贷款|担保|贴息)/.test(text)) return '金融';

  return null;
}

function inferApplicableTarget(text) {
  const targets = [];

  if (/(企业|用人单位|中小企业|小微企业|市场主体)/.test(text)) {
    targets.push('企业');
  }

  if (/(人才|个人|毕业生|博士|硕士|本科|技能人才|高校毕业生)/.test(text)) {
    targets.push('人才/个人');
  }

  if (text.includes('园区')) {
    targets.push('园区');
  }

  return targets.length ? targets.join('、') : null;
}

function extractDate(text) {
  const match = text.match(/(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?/);

  if (!match) return null;

  const [, year, month, day] = match;

  return `${year}-${month.padStart(2, '0')}-${day.padStart(2, '0')}`;
}

function toIsoDate(year, month, day) {
  return `${year}-${month.padStart(2, '0')}-${day.padStart(2, '0')}`;
}

function extractDateRange(text) {
  const patterns = [
    /(?:申报|申请|受理|办理|征集|兑现)(?:时间|期限|日期)?[：:\s]*(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?\s*(?:至|到|-|—|－|~|～)\s*(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?/,
    /(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?\s*(?:至|到|-|—|－|~|～)\s*(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?.{0,20}(?:申报|申请|受理|征集)/,
  ];

  for (const pattern of patterns) {
    const match = text.match(pattern);

    if (match) {
      return {
        start: toIsoDate(match[1], match[2], match[3]),
        end: toIsoDate(match[4], match[5], match[6]),
      };
    }
  }

  return {
    start: null,
    end: null,
  };
}

function extractIssuingAuthority(text, fallback) {
  const patterns = [
    /发布机构[:：]\s*([^\s]+)/,
    /发布单位[:：]\s*([^\s]+)/,
    /发文机关[:：]\s*([^\s]+)/,
    /印发单位[:：]\s*([^\s]+)/,
  ];

  for (const pattern of patterns) {
    const match = text.match(pattern);

    if (match) {
      return match[1].slice(0, 100);
    }
  }

  return fallback || null;
}

function extractPolicyNumber(text) {
  const patterns = [
    /(渝|并|晋|成)[^\s，。；]{0,12}[〔\[]20\d{2}[〕\]][^\s，。；]{0,8}号/,
    /文号[:：]\s*([^\s，。；]{4,60}号)/,
    /索引号[:：]\s*([^\s，。；]{4,80})/,
  ];

  for (const pattern of patterns) {
    const match = text.match(pattern);

    if (match) {
      return (match[1] || match[0]).slice(0, 120);
    }
  }

  return null;
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function extractSection(text, headings, maxLen = 1200) {
  const escaped = headings.map(escapeRegExp).join('|');

  const pattern = new RegExp(
    `(?:${escaped})[：:\\s]*(.{20,${maxLen}}?)(?:一、|二、|三、|四、|五、|六、|七、|八、|九、|十、|附件|联系人|联系方式|$)`,
  );

  const match = text.match(pattern);

  return match ? normalizeText(match[1]).slice(0, maxLen) : null;
}

function trimTrailingPunctuation(url) {
  return String(url || '').replace(/[，。；、)）】》"'<>]+$/g, '');
}

function extractRawUrls(text, source) {
  const matches = text.match(rawUrlPattern) || [];

  return matches
    .map(trimTrailingPunctuation)
    .filter((url) => allowedApplyUrl(url, source));
}

function scoreApplyCandidate(candidate, source) {
  const text = normalizeText(`${candidate.text || ''} ${candidate.url || ''}`);
  let score = 0;

  if (/(申报入口|申请入口|办理入口|政策兑现|兑现入口|申报系统|申请系统|服务平台|网上申报|在线申报)/.test(text)) {
    score += 8;
  }

  if (/(申报|申请|申领|办理|兑现|入口|系统|平台|登录)/.test(text)) {
    score += 4;
  }

  if (/(渝快办|重庆英才|惠企|政策通|涉企政策|人才补贴|补贴补助|m12333|sxzwfw|zwykb|cqtalent)/i.test(text)) {
    score += 5;
  }

  if (source.apply_domains?.some((domain) => text.includes(domain))) {
    score += 3;
  }

  if (attachmentPattern.test(candidate.url || '')) {
    score -= 5;
  }

  return score;
}

async function sleep(ms) {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

async function openFreshPage(context, url, options = {}) {
  const {
    timeout = 60000,
    waitMs = 1800,
    retries = 1,
  } = options;

  let lastError = null;

  for (let attempt = 0; attempt <= retries; attempt += 1) {
    const page = await context.newPage();

    try {
      page.setDefaultNavigationTimeout(timeout);
      page.setDefaultTimeout(timeout);

      await page.goto(url, {
        waitUntil: 'domcontentloaded',
        timeout,
      });

      await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {});
      await sleep(waitMs);

      return page;
    } catch (error) {
      lastError = error;
      await page.close().catch(() => {});

      if (attempt < retries) {
        await sleep(1200);
      }
    }
  }

  throw lastError;
}

async function collectPageLinks(page) {
  return page.$$eval('a', (anchors) =>
    anchors.map((anchor) => ({
      href: anchor.href,
      text: (anchor.textContent || anchor.getAttribute('title') || '').trim(),
      title: anchor.getAttribute('title') || '',
    })),
  );
}

async function collectLinks(page, source, maxCandidates) {
  const links = await collectPageLinks(page);
  const seen = new Set();
  const candidates = [];

  for (const link of links) {
    const text = normalizeText(link.text || link.title);
    const href = unwrapBingUrl(link.href);

    if (!allowedUrl(href, source)) continue;
    if (!looksLikePolicyLink(text, href, source)) continue;
    if (seen.has(href)) continue;

    seen.add(href);
    candidates.push({
      url: href,
      linkText: text,
    });

    if (candidates.length >= maxCandidates) break;
  }

  return candidates;
}

async function collectCandidatesFromUrl(context, source, startUrl, maxCandidatesPerDiscovery) {
  const page = await openFreshPage(context, startUrl, {
    timeout: 60000,
    waitMs: startUrl.includes('bing.com') ? 2500 : 1500,
    retries: 1,
  });

  try {
    return await collectLinks(page, source, maxCandidatesPerDiscovery);
  } finally {
    await page.close().catch(() => {});
  }
}

async function extractApplyAndAttachmentLinks(page, source, bodyText) {
  const links = await collectPageLinks(page).catch(() => []);
  const applyCandidates = [];
  const attachments = [];

  for (const link of links) {
    const text = normalizeText(link.text || link.title);
    const href = trimTrailingPunctuation(link.href);

    if (!href || !/^https?:\/\//i.test(href)) continue;

    let parsed = null;

    try {
      parsed = new URL(href);
    } catch {
      continue;
    }

    if (attachmentPattern.test(parsed.pathname)) {
      attachments.push({
        title: text || path.basename(parsed.pathname),
        url: href,
      });
      continue;
    }

    if (
      allowedApplyUrl(href, source) &&
      applyAnchorPatterns.some((pattern) => pattern.test(`${text} ${href}`))
    ) {
      applyCandidates.push({
        text,
        url: href,
        source: 'anchor',
      });
    }
  }

  for (const url of extractRawUrls(bodyText, source)) {
    applyCandidates.push({
      text: '正文提取链接',
      url,
      source: 'raw_text',
    });
  }

  for (const fixedUrl of source.default_apply_urls || []) {
    if (allowedApplyUrl(fixedUrl, source)) {
      applyCandidates.push({
        text: '配置兜底入口',
        url: fixedUrl,
        source: 'source_config',
      });
    }
  }

  const uniqueApplyCandidates = uniqBy(applyCandidates, (item) => item.url)
    .map((candidate) => ({
      ...candidate,
      score: scoreApplyCandidate(candidate, source),
    }))
    .sort((a, b) => b.score - a.score);

  return {
    applyCandidates: uniqueApplyCandidates,
    bestApplyUrl: uniqueApplyCandidates[0]?.url || null,
    attachments: uniqBy(attachments, (item) => item.url).slice(0, 30),
  };
}

function extractApplicationChannels(text, source) {
  const channels = new Set(source.default_apply_channels || []);

  const patterns = [
    ['渝快办', /渝快办|重庆政务服务网/],
    ['重庆英才网/重庆英才服务', /重庆英才|英才服务/],
    ['太原市人才补贴（助）申报系统', /太原市人才补贴|人才补贴（助）申报系统|m12333/],
    ['山西省涉企政策一站式综合服务平台', /涉企政策.{0,10}一站式|sxzwfw|免申即享/],
    ['区县公共就业服务机构', /公共就业服务机构|就业服务中心|街道|乡镇/],
    ['专项资金管理系统', /专项资金管理系统|专项资金申报系统/],
  ];

  for (const [name, pattern] of patterns) {
    if (pattern.test(text)) {
      channels.add(name);
    }
  }

  return Array.from(channels);
}

async function extractRecordFromLoadedPage(page, source, candidate) {
  const extractedTitle = normalizeText(
    await page
      .locator('h1, h2, .title, [class*=title], [id*=title]')
      .first()
      .textContent({ timeout: 5000 })
      .catch(() => candidate.linkText),
  ).slice(0, 255);

  const title = isBadExtractedTitle(extractedTitle)
    ? candidate.linkText.slice(0, 255)
    : (extractedTitle || candidate.linkText).slice(0, 255);

  const bodyText = normalizeText(
    await page
      .locator('article, .article, .content, .TRS_Editor, [class*=content], [id*=content], body')
      .first()
      .innerText({ timeout: 10000 })
      .catch(() => ''),
  );

  const searchable = `${title}\n${bodyText}`;
  const isApplicationPolicy = isApplicationPolicyText(searchable, source);
  const dateRange = extractDateRange(searchable);

  const {
    applyCandidates,
    bestApplyUrl,
    attachments,
  } = await extractApplyAndAttachmentLinks(page, source, searchable);

  const applicationChannels = extractApplicationChannels(searchable, source);

  return {
    id: makePolicyId(candidate.url),
    title: title || candidate.linkText.slice(0, 255),
    policy_number: extractPolicyNumber(searchable),
    issuing_authority: extractIssuingAuthority(searchable, source.default_issuing_authority),
    level: source.level || null,
    policy_type: inferPolicyType(searchable),
    support_domain: inferSupportDomain(searchable),
    applicable_target: inferApplicableTarget(searchable),
    department_category: null,
    classification: {
      source_name: source.name,
      crawl_method: 'playwright_browser',
      raw_link_text: candidate.linkText,
    },
    support_details: extractSection(searchable, [
      '支持内容',
      '补助标准',
      '补贴标准',
      '奖励标准',
      '支持标准',
    ]),
    application_info: {
      source_url: candidate.url,
      crawl_region: source.region,
      is_application_policy: isApplicationPolicy,
      crawler_judgement: isApplicationPolicy ? 'application_policy' : 'candidate',
      final_gate: 'llm_filter_recommended',
      apply_url_candidates: applyCandidates,
      apply_channels: applicationChannels,
      attachments,
    },
    conditions: extractSection(searchable, [
      '申报条件',
      '申请条件',
      '支持条件',
      '基本条件',
    ]),
    prerequisites: extractSection(searchable, [
      '前置条件',
      '资格条件',
      '认定条件',
    ]),
    materials_required: extractSection(searchable, [
      '申报材料',
      '申请材料',
      '提交材料',
      '所需材料',
    ]),
    source_type: 'government',
    source_park_id: null,
    is_opc_policy: false,
    region: source.region,
    status: 'active',
    review_status: 'unreviewed',
    original_text: bodyText.slice(0, 60000),
    interpretation: null,
    publish_date: extractDate(searchable),
    effective_date: null,
    expiry_date: null,
    apply_start_date: dateRange.start,
    apply_end_date: dateRange.end,
    official_url: candidate.url,
    apply_url: bestApplyUrl,
  };
}

async function extractRecordWithFreshPage(context, source, candidate) {
  const page = await openFreshPage(context, candidate.url, {
    timeout: 60000,
    waitMs: 1200,
    retries: 1,
  });

  try {
    return await extractRecordFromLoadedPage(page, source, candidate);
  } finally {
    await page.close().catch(() => {});
  }
}

async function closeOutput(output) {
  await new Promise((resolve) => {
    output.end(resolve);
  });
}

async function crawl() {
  const args = parseArgs();
  const config = JSON.parse(fs.readFileSync(args.config, 'utf8'));

  fs.mkdirSync(path.dirname(args.output), { recursive: true });

  const executablePath = localBrowserPaths.find((browserPath) => fs.existsSync(browserPath));

  const browser = await chromium.launch({
    headless: !args.headful,
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
    executablePath: process.env.PLAYWRIGHT_EXECUTABLE_PATH || executablePath,
  });

  const context = await browser.newContext({
    locale: 'zh-CN',
    viewport: {
      width: 1440,
      height: 1000,
    },
    userAgent:
      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36',
  });

  const output = fs.createWriteStream(args.output, { encoding: 'utf8' });
  let total = 0;

  try {
    for (const source of config.sources || []) {
      console.log(`[source] ${source.name}`);

      const sourceCandidates = [];

      const discoveryUrls = [
        ...(source.start_urls || []),
        ...(args.noSearch ? [] : buildSearchUrls(source)),
      ];

      const maxCandidatesPerDiscovery = Math.max(args.maxPerSource * 8, 40);

      for (const startUrl of discoveryUrls) {
        try {
          const candidates = await collectCandidatesFromUrl(
            context,
            source,
            startUrl,
            maxCandidatesPerDiscovery,
          );

          sourceCandidates.push(...candidates);
          console.log(`[source] ${startUrl} candidates=${candidates.length}`);
        } catch (error) {
          console.log(`[warn] list failed: ${startUrl} (${error.message})`);
        }
      }

      const uniqueCandidates = Array.from(
        new Map(sourceCandidates.map((candidate) => [candidate.url, candidate])).values(),
      );

      console.log(`[source] ${source.name} unique candidates=${uniqueCandidates.length}`);

      let savedForSource = 0;

      for (const candidate of uniqueCandidates) {
        try {
          const record = await extractRecordWithFreshPage(context, source, candidate);

          if (!record.original_text || record.original_text.length < args.minTextLength) {
            console.log(`[skip] too little text: ${candidate.url}`);
            continue;
          }

          if (!args.broad && !record.application_info?.is_application_policy) {
            console.log(`[skip] not application policy: ${record.title}`);
            continue;
          }

          output.write(`${JSON.stringify(record)}\n`);

          total += 1;
          savedForSource += 1;

          const marker = record.application_info?.is_application_policy ? 'ok' : 'candidate';
          const applyMarker = record.apply_url ? 'apply_url=yes' : 'apply_url=no';

          console.log(`[${marker}] ${applyMarker} ${record.region} ${record.title}`);

          if (total > 0 && total % 25 === 0) {
            console.log(`[progress] saved total=${total}`);
          }

          if (savedForSource >= args.maxPerSource) {
            break;
          }
        } catch (error) {
          console.log(`[warn] detail failed: ${candidate.url} (${error.message})`);
        }
      }
    }
  } finally {
    await closeOutput(output);
    await context.close().catch(() => {});
    await browser.close().catch(() => {});
  }

  console.log(`[done] wrote ${total} records to ${args.output}`);
}

crawl().catch((error) => {
  console.error(error);
  process.exit(1);
});