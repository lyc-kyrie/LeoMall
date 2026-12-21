// =====================================================================
// 本地 SVG sprite 插件（2026-12-21 依赖治理）
// 替代失维护的 vite-plugin-svg-icons（其 svg-baker 传递链携带
// braces/micromatch/postcss/css-what/svgo 等存量 CVE，且无法安全 override）。
// 行为契约与原插件一致：
//   - iconDirs 下的 *.svg 经 svgo 优化后拼成 <symbol id="icon-[name]"> sprite；
//   - 提供 virtual:svg-icons-register 虚拟模块，import 即把 sprite 注入 body；
//   - SvgIcon 组件继续用 <use xlink:href="#icon-xxx">，无需改动；
//   - 默认去除 fill/fill-rule（与原插件一致），让 CSS currentColor 生效；
//   - dev 下 svg 文件增删改触发整页重载。
// 依赖：svgo（ESM，活跃维护，vite.config 本身即 ESM）。
// =====================================================================
import fs from 'node:fs'
import path from 'node:path'
import { optimize } from 'svgo'

const VIRTUAL_ID = 'virtual:svg-icons-register'
const RESOLVED_ID = '\0' + VIRTUAL_ID
const DOM_ID = '__leomall_svg_icons__'

const svgoConfig = {
  multipass: true,
  plugins: [
    { name: 'preset-default', params: { overrides: { removeViewBox: false } } },
    { name: 'removeAttrs', params: { attrs: '(fill|fill-rule)' } }
  ]
}

export function svgSpritePlugin({ iconDirs, symbolId = 'icon-[name]' }) {
  let sprite = ''

  function buildSprite() {
    const symbols = []
    for (const dir of iconDirs) {
      if (!fs.existsSync(dir)) continue
      const files = fs.readdirSync(dir).filter(f => f.toLowerCase().endsWith('.svg')).sort()
      for (const file of files) {
        const name = path.basename(file, path.extname(file))
        const raw = fs.readFileSync(path.join(dir, file), 'utf8')
        const { data } = optimize(raw, svgoConfig)
        const viewBox = (data.match(/viewBox="([^"]+)"/) || [])[1]
        const inner = data.replace(/^<svg[^>]*>/, '').replace(/<\/svg>\s*$/, '')
        const id = symbolId.replace('[name]', name)
        symbols.push(`<symbol id="${id}"${viewBox ? ` viewBox="${viewBox}"` : ''}>${inner}</symbol>`)
      }
    }
    sprite = `<svg xmlns="http://www.w3.org/2000/svg" style="position:absolute;width:0;height:0;overflow:hidden" aria-hidden="true">${symbols.join('')}</svg>`
  }

  return {
    name: 'leomall-svg-sprite',
    enforce: 'pre',
    buildStart() {
      buildSprite()
    },
    resolveId(id) {
      if (id === VIRTUAL_ID) return RESOLVED_ID
    },
    load(id) {
      if (id !== RESOLVED_ID) return
      return `const sprite = ${JSON.stringify(sprite)};
function inject() {
  if (document.getElementById('${DOM_ID}')) return;
  const div = document.createElement('div');
  div.id = '${DOM_ID}';
  div.innerHTML = sprite;
  document.body.insertBefore(div, document.body.firstChild);
}
if (document.body) inject();
else document.addEventListener('DOMContentLoaded', inject);
`
    },
    configureServer(server) {
      for (const dir of iconDirs) server.watcher.add(dir)
      const isSvg = f => f.toLowerCase().endsWith('.svg') && iconDirs.some(d => f.startsWith(d))
      const reload = f => {
        if (!isSvg(f)) return
        buildSprite()
        server.ws.send({ type: 'full-reload' })
      }
      server.watcher.on('change', reload)
      server.watcher.on('add', reload)
      server.watcher.on('unlink', reload)
    }
  }
}