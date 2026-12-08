#!/usr/bin/env node
/**
 * «Отпечаток» функций фронтенда для переноса редизайна: что есть на каждом экране.
 *
 * Для каждого адреса из App.tsx скрипт проходит страницу и ВСЕ её локальные импорты
 * (компоненты, хуки, константы) и собирает:
 *   text    — тексты интерфейса: JSX-текст, aria-label/title/placeholder/alt/label,
 *             строки с кириллицей (варианты фильтров, столбцы, пресеты, тосты, пустые состояния);
 *   api     — вызовы сервера: `studentsApi.list`, `GET /acts/table`;
 *   perm    — проверки прав: `can(students, manage)`, `permission={[...]}` у маршрута;
 *   param   — параметры адреса: searchParams.get/set('x');
 *   storage — ключи localStorage/sessionStorage;
 *   testid  — data-testid;
 *   link    — переходы: to="/x", navigate('/x'), href="/x";
 *   event   — live-события и подписки вида `finance.changed`.
 *
 * Запуск (из frontend/):
 *   node scripts/redesign-fingerprint.mjs --write   — снять эталон в ../redesign/fingerprint/baseline.json
 *   node scripts/redesign-fingerprint.mjs --check   — сравнить с эталоном, отчёт в ../redesign/fingerprint/report.md,
 *                                                   код 1, если что-то пропало и не объяснено.
 *   node scripts/redesign-fingerprint.mjs --check --route /students   — только один адрес (можно несколько --route).
 *
 * Объяснить пропажу (переименовали подпись, перенесли функцию в другое место) —
 * в ../redesign/fingerprint/allowed-removals.json:
 *   { "/students": { "text": { "Старая подпись": "теперь «Новая подпись», кнопка в строке справа" } },
 *     "*": { "api": { "notesApi.old": "эндпоинт удалён в бэкенде в коммите abc123" } } }
 * Значение «→ /адрес …» значит «перенесено туда»: скрипт проверит, что пункт есть на том адресе
 * (или в оболочке, например «→ Кабинет сотрудника (WorkspaceLayout)»).
 * Ключ "*" внутри адреса объясняет весь экран сразу: { "/statistics": { "*": "убрана решением владельца 04.12" } }.
 * Добавленное не мешает. Пропало без объяснения — ошибка.
 */
import fs from 'node:fs'
import path from 'node:path'
import ts from 'typescript'

const FRONT = path.resolve(import.meta.dirname, '..')
const SRC = path.join(FRONT, 'src')
const OUT = path.resolve(FRONT, '..', 'redesign', 'fingerprint')
const BASELINE = path.join(OUT, 'baseline.json')
const ALLOWED = path.join(OUT, 'allowed-removals.json')
const REPORT = path.join(OUT, 'report.md')

// Обёртки маршрутов и оболочки — не «страница». Оболочки снимаются отдельно (раздел shells).
const WRAPPERS = new Set(['ProtectedRoute', 'StudentRoute', 'WorkspaceRoute', 'Navigate', 'React.Suspense',
  'StudentCardErrorBoundary', 'Outlet', 'Fragment', 'React.Fragment'])
const SHELLS = { AppLayout: 'CRM (AppLayout)', WorkspaceLayout: 'Кабинет сотрудника (WorkspaceLayout)',
  StudentPortalLayout: 'Кабинет ученика (StudentPortalLayout)' }
// Определения клиента API и примитивы UI — общая база, не функции экранов.
const SKIP_DIRS = [path.join(SRC, 'api'), path.join(SRC, 'contexts'), path.join(SRC, 'components', 'ui', 'primitives')]
const TEXT_ATTRS = new Set(['aria-label', 'title', 'placeholder', 'alt', 'label', 'description', 'emptyText',
  'emptyMessage', 'tooltip', 'hint', 'subtitle', 'confirmText', 'cancelText', 'heading'])
const CYR = /[А-Яа-яЁё]/
const HTTP = new Set(['get', 'post', 'put', 'patch', 'delete'])

// ------------------------------------------------------------------ разбор файлов
const cache = new Map()
function parse(file) {
  if (!cache.has(file)) {
    const text = fs.readFileSync(file, 'utf8')
    cache.set(file, ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true,
      file.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS))
  }
  return cache.get(file)
}

function resolveImport(from, spec) {
  let base
  if (spec.startsWith('@/')) base = path.join(SRC, spec.slice(2))
  else if (spec.startsWith('.')) base = path.resolve(path.dirname(from), spec)
  else return null
  for (const cand of [base, `${base}.tsx`, `${base}.ts`, path.join(base, 'index.tsx'), path.join(base, 'index.ts')]) {
    if (fs.existsSync(cand) && fs.statSync(cand).isFile()) return cand
  }
  return null
}

function localImports(file) {
  const sf = parse(file)
  const out = new Set()
  const visit = (node) => {
    let spec
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
      if (node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)) {
        if (ts.isImportDeclaration(node) && node.importClause?.isTypeOnly) spec = null
        else spec = node.moduleSpecifier.text
      }
    } else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword
      && node.arguments[0] && ts.isStringLiteral(node.arguments[0])) {
      spec = node.arguments[0].text
    }
    if (spec) {
      const r = resolveImport(file, spec)
      if (r && !r.includes('.test.') && !SKIP_DIRS.some((d) => r.startsWith(d + path.sep))) out.add(r)
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return out
}

function closure(entries) {
  const seen = new Set()
  const stack = [...entries]
  while (stack.length) {
    const f = stack.pop()
    if (seen.has(f)) continue
    seen.add(f)
    for (const n of localImports(f)) if (!seen.has(n)) stack.push(n)
  }
  return seen
}

// ------------------------------------------------------------------ что собираем из файла
const clean = (s) => s.replace(/\s+/g, ' ').trim()
const strOf = (n) => (n && (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) ? n.text : null)
const tplHead = (n) => (n && ts.isTemplateExpression(n) ? n.head.text : null)
function nameOf(expr) {
  if (ts.isIdentifier(expr)) return expr.text
  if (ts.isPropertyAccessExpression(expr)) return `${nameOf(expr.expression)}.${expr.name.text}`
  return '?'
}

const fileItems = new Map()
function itemsOf(file) {
  if (fileItems.has(file)) return fileItems.get(file)
  const sf = parse(file)
  const items = { text: new Set(), api: new Set(), perm: new Set(), param: new Set(), storage: new Set(),
    testid: new Set(), link: new Set(), event: new Set() }
  const addText = (s) => { const c = clean(s ?? ''); if (c.length >= 2 && /[\p{L}]/u.test(c)) items.text.add(c) }
  const visit = (node) => {
    if (ts.isJsxText(node)) addText(node.text)
    else if (ts.isJsxAttribute(node)) {
      const attr = node.name.getText(sf)
      const init = node.initializer
      const val = init && ts.isStringLiteral(init) ? init.text
        : init && ts.isJsxExpression(init) ? (strOf(init.expression) ?? tplHead(init.expression)) : null
      if (val != null) {
        if (attr === 'data-testid') items.testid.add(val)
        else if ((attr === 'to' || attr === 'href') && val.startsWith('/')) items.link.add(val.split('?')[0])
        else if (TEXT_ATTRS.has(attr)) addText(val)
      }
      if (attr === 'permission' && init && ts.isJsxExpression(init) && init.expression
        && ts.isArrayLiteralExpression(init.expression)) {
        const p = init.expression.elements.map(strOf).filter(Boolean)
        if (p.length) items.perm.add(`route ${p.join(':')}`)
      }
    } else if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
      const s = node.text
      const parent = node.parent
      const isImport = parent && (ts.isImportDeclaration(parent) || ts.isExportDeclaration(parent))
      if (!isImport) {
        if (CYR.test(s)) addText(s)
        if (/^teentech:/.test(s)) items.storage.add(s)
        if (/^[a-z_]+(\.[a-z_]+)+$/.test(s) && !/\.(tsx?|png|svg|pdf|xlsx|csv|json|com|kz|ru)$/.test(s)) items.event.add(s)
      }
    } else if (ts.isTemplateExpression(node)) {
      const parts = [node.head.text, ...node.templateSpans.map((sp) => sp.literal.text)]
      for (const p of parts) if (CYR.test(p)) addText(p)
      if (/^teentech:/.test(node.head.text)) items.storage.add(`${node.head.text}…`)
    } else if (ts.isCallExpression(node)) {
      const callee = node.expression
      const a0 = node.arguments[0], a1 = node.arguments[1]
      if (ts.isPropertyAccessExpression(callee)) {
        const obj = nameOf(callee.expression)
        const m = callee.name.text
        if (/Api$/.test(obj)) items.api.add(`${obj}.${m}`)
        if ((obj === 'api' || obj === 'client' || obj === 'axios') && HTTP.has(m)) {
          const p = strOf(a0) ?? tplHead(a0)
          if (p) items.api.add(`${m.toUpperCase()} ${p}`)
        }
        if (/(^|\.)searchParams$|(^|\.)params$|^search$/.test(obj) && ['get', 'set', 'delete', 'has', 'getAll'].includes(m)) {
          const k = strOf(a0); if (k) items.param.add(k)
        }
        if (/(local|session)Storage$/.test(obj)) {
          const k = strOf(a0) ?? tplHead(a0); if (k) items.storage.add(k)
        }
      }
      const fn = nameOf(callee)
      if (/(^|\.)(can|hasPermission|canAccess)$/.test(fn)) {
        const r = strOf(a0), act = strOf(a1)
        if (r) items.perm.add(`can ${r}:${act ?? '*'}`)
      }
      if (/(^|\.)navigate$/.test(fn)) { const t = strOf(a0) ?? tplHead(a0); if (t && t.startsWith('/')) items.link.add(t.split('?')[0]) }
      if (/^use(Live|Ws|Socket|Event|Realtime)/.test(fn) || /(subscribe|on)$/.test(fn)) {
        const e = strOf(a0); if (e && /^[a-z_]+[.:][a-z_.]+$/.test(e)) items.event.add(e)
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  fileItems.set(file, items)
  return items
}

function merge(files) {
  const acc = {}
  for (const f of files) {
    for (const [k, set] of Object.entries(itemsOf(f))) {
      acc[k] ??= new Set()
      for (const v of set) acc[k].add(v)
    }
  }
  return Object.fromEntries(Object.entries(acc).map(([k, s]) => [k, [...s].sort((a, b) => a.localeCompare(b, 'ru'))]))
}

// ------------------------------------------------------------------ маршруты из App.tsx
function readRoutes() {
  const appFile = path.join(SRC, 'App.tsx')
  const sf = parse(appFile)
  const where = new Map() // компонент → файл
  const visit = (node) => {
    if (ts.isImportDeclaration(node) && node.importClause?.namedBindings && ts.isNamedImports(node.importClause.namedBindings)) {
      const r = resolveImport(appFile, node.moduleSpecifier.text)
      if (r) for (const el of node.importClause.namedBindings.elements) where.set(el.name.text, r)
    }
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
      let spec
      const find = (n) => {
        if (ts.isCallExpression(n) && n.expression.kind === ts.SyntaxKind.ImportKeyword && strOf(n.arguments[0])) spec = n.arguments[0].text
        ts.forEachChild(n, find)
      }
      find(node.initializer)
      if (spec) { const r = resolveImport(appFile, spec); if (r) where.set(node.name.text, r) }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)

  const routes = []
  const tagName = (n) => n.tagName.getText(sf)
  // Функции-обёртки в самом App.tsx (HomeRoute, PendingApprovalRoute…): какие компоненты они рисуют.
  const inlineTags = new Map()
  for (const st of sf.statements) {
    if (ts.isFunctionDeclaration(st) && st.name && st.body) {
      const tags = []
      const w = (n) => { if (ts.isJsxSelfClosingElement(n) || ts.isJsxOpeningElement(n)) tags.push(tagName(n)); ts.forEachChild(n, w) }
      w(st.body)
      inlineTags.set(st.name.text, tags)
    }
  }
  const visitRoutes = (node) => {
    if ((ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && tagName(node) === 'Route') {
      const attrs = Object.fromEntries(node.attributes.properties.filter(ts.isJsxAttribute)
        .map((a) => [a.name.getText(sf), a.initializer]))
      let paths = []
      const p = attrs.path
      if (p && ts.isStringLiteral(p)) paths = [p.text]
      else if (p && ts.isJsxExpression(p) && p.expression && ts.isIdentifier(p.expression)) {
        // {['/a', '/b'].map((path) => <Route path={path} …/>)}
        let up = node.parent
        while (up && !ts.isCallExpression(up)) up = up.parent
        const arr = up && ts.isPropertyAccessExpression(up.expression) && up.expression.expression
        if (arr && ts.isArrayLiteralExpression(arr)) paths = arr.elements.map(strOf).filter(Boolean)
      }
      const el = attrs.element
      const comps = [], perms = []
      let redirect = null
      if (el && ts.isJsxExpression(el) && el.expression) {
        const walk = (n) => {
          if (ts.isJsxSelfClosingElement(n) || ts.isJsxOpeningElement(n)) {
            const t = tagName(n)
            if (t === 'Navigate') {
              const to = n.attributes.properties.find((a) => ts.isJsxAttribute(a) && a.name.getText(sf) === 'to')
              redirect = to?.initializer && ts.isStringLiteral(to.initializer) ? to.initializer.text : '(вычисляется)'
            }
            for (const a of n.attributes.properties) {
              if (ts.isJsxAttribute(a) && a.name.getText(sf) === 'permission' && a.initializer && ts.isJsxExpression(a.initializer)
                && a.initializer.expression && ts.isArrayLiteralExpression(a.initializer.expression)) {
                perms.push(`route ${a.initializer.expression.elements.map(strOf).filter(Boolean).join(':')}`)
              }
            }
            comps.push(t)
            if (inlineTags.has(t)) for (const x of inlineTags.get(t)) if (x !== 'Navigate') comps.push(x)
          }
          ts.forEachChild(n, walk)
        }
        walk(el.expression)
      }
      for (const path_ of paths) routes.push({ path: path_, comps, perms, redirect })
    }
    ts.forEachChild(node, visitRoutes)
  }
  visitRoutes(sf)
  return { routes, where, appFile }
}

function snapshot() {
  const { routes, where } = readRoutes()
  const out = { routes: {}, shells: {}, generated_from: 'frontend/src (App.tsx и все локальные импорты страниц)' }
  for (const r of routes) {
    const key = out.routes[r.path] ? `${r.path} #${Object.keys(out.routes).filter((k) => k.startsWith(r.path + ' #')).length + 2}` : r.path
    if (r.redirect) { out.routes[key] = { redirect: r.redirect }; continue }
    const shell = r.comps.find((c) => SHELLS[c]) ?? null
    const pages = r.comps.filter((c) => !WRAPPERS.has(c) && !SHELLS[c] && where.has(c))
    const inline = r.comps.filter((c) => !WRAPPERS.has(c) && !SHELLS[c] && !where.has(c) && /^[A-Z]/.test(c))
    const files = closure(pages.map((c) => where.get(c)))
    const items = merge(files)
    if (r.perms.length) items.perm = [...new Set([...(items.perm ?? []), ...r.perms])].sort()
    out.routes[key] = {
      shell: shell ? SHELLS[shell] : null,
      pages: pages.map((c) => `${c} — ${path.relative(FRONT, where.get(c))}`),
      ...(inline.length ? { inline_in_app_tsx: inline } : {}),
      files: [...files].map((f) => path.relative(FRONT, f)).sort(),
      items,
    }
  }
  for (const [comp, label] of Object.entries(SHELLS)) {
    if (!where.has(comp)) continue
    const files = closure([where.get(comp)])
    out.shells[label] = { files: [...files].map((f) => path.relative(FRONT, f)).sort(), items: merge(files) }
  }
  return out
}

// ------------------------------------------------------------------ сравнение
function compare(base, now, only) {
  const allowed = fs.existsSync(ALLOWED) ? JSON.parse(fs.readFileSync(ALLOWED, 'utf8')) : {}
  const reasonFor = (route, cat, item) => allowed[route]?.[cat]?.[item] ?? allowed['*']?.[cat]?.[item] ?? allowed[route]?.['*']
  const problems = [], explained = []
  // «→ /адрес …» — пункт перенесён: проверяем, что он правда есть там.
  const movedOk = (why, cat, item) => {
    const m = /^→\s*(\S+)/.exec(why)
    if (!m) return true
    const target = now.routes[m[1]] ?? now.shells[m[1]]
    return Boolean(target?.items?.[cat]?.includes(item))
  }
  const isAllowed = (route, cat, item) => {
    const why = reasonFor(route, cat, item)
    if (!why) return null
    return movedOk(why, cat, item) ? why : null
  }
  const scopes = [
    ...Object.entries(base.routes).map(([k, v]) => ['route', k, v, now.routes[k]]),
    ...Object.entries(base.shells).map(([k, v]) => ['shell', k, v, now.shells[k]]),
  ]
  for (const [kind, key, b, n] of scopes) {
    if (only.length && !only.includes(key)) continue
    if (!n || (n.redirect && !b.redirect)) {
      const whole = allowed[key]?.['*']
      if (whole && !/^→/.test(whole)) { explained.push({ key, cat: 'экран', item: n ? `теперь переадресация на ${n.redirect}` : 'убран', why: whole }); continue }
      if (!n) { problems.push({ key, cat: kind === 'route' ? 'маршрут' : 'оболочка', item: 'пропал целиком' }); continue }
    }
    if (b.redirect) { if (n.redirect !== b.redirect) problems.push({ key, cat: 'redirect', item: `${b.redirect} → ${n.redirect ?? 'нет'}` }); continue }
    for (const [cat, list] of Object.entries(b.items ?? {})) {
      const have = new Set(n?.items?.[cat] ?? [])
      for (const item of list) {
        if (have.has(item)) continue
        const why = isAllowed(key, cat, item)
        const claimed = reasonFor(key, cat, item)
        if (why) explained.push({ key, cat, item, why })
        else problems.push({ key, cat, item: claimed ? `${item}  ⟵ указано «${claimed}», но там этого нет` : item })
      }
    }
  }
  return { problems, explained }
}

function writeReport({ problems, explained }, only) {
  const lines = ['# Сверка функций до и после редизайна', '',
    `Сформировано ${new Date().toISOString().slice(0, 16).replace('T', ' ')} UTC${only.length ? ` · адреса: ${only.join(', ')}` : ''}.`, '',
    problems.length ? `**Пропало без объяснения: ${problems.length}.** Вернуть в интерфейс или объяснить в allowed-removals.json.`
      : '**Всё на месте** (или объяснено в allowed-removals.json).', '']
  const group = (arr) => arr.reduce((m, p) => ((m[p.key] ??= []).push(p), m), {})
  for (const [key, arr] of Object.entries(group(problems))) {
    lines.push(`## ${key}`, '')
    for (const p of arr) lines.push(`- [ ] **${p.cat}**: ${p.item}`)
    lines.push('')
  }
  if (explained.length) {
    lines.push('## Объяснённые изменения', '')
    for (const p of explained) lines.push(`- ${p.key} · ${p.cat}: «${p.item}» — ${p.why}`)
  }
  fs.writeFileSync(REPORT, lines.join('\n') + '\n')
}

// ------------------------------------------------------------------ запуск
const args = process.argv.slice(2)
const only = args.flatMap((a, i) => (a === '--route' ? [args[i + 1]] : []))
fs.mkdirSync(OUT, { recursive: true })
const now = snapshot()
if (args.includes('--write')) {
  fs.writeFileSync(BASELINE, JSON.stringify(now, null, 1) + '\n')
  const n = Object.values(now.routes).reduce((s, r) => s + Object.values(r.items ?? {}).reduce((a, l) => a + l.length, 0), 0)
  console.log(`Эталон: ${Object.keys(now.routes).length} адресов, ${Object.keys(now.shells).length} оболочки, ${n} пунктов → ${path.relative(process.cwd(), BASELINE)}`)
} else if (args.includes('--check')) {
  if (!fs.existsSync(BASELINE)) { console.error('Нет эталона: сначала --write на коде ДО редизайна'); process.exit(2) }
  const base = JSON.parse(fs.readFileSync(BASELINE, 'utf8'))
  const res = compare(base, now, only)
  writeReport(res, only)
  console.log(res.problems.length
    ? `Пропало без объяснения: ${res.problems.length}. Отчёт: ${path.relative(process.cwd(), REPORT)}`
    : `Всё на месте (объяснено изменений: ${res.explained.length}). Отчёт: ${path.relative(process.cwd(), REPORT)}`)
  process.exit(res.problems.length ? 1 : 0)
} else {
  console.log('Укажите --write (снять эталон) или --check (сравнить). Подробности — в начале файла.')
}
