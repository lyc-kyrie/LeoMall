import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function resolve(dir = '') {
  return path.join(__dirname, './src', dir);
}

// H5 与后端保持同源：dev / preview 都由 vite 把 /leomall/wx 反代到 8080，并剥离浏览器 Origin。
// 后端 CORS 白名单默认空（P1-1），跨域请求会被拒；同源转发从根上不需要 CORS。
const apiProxy = {
  '/leomall/wx': {
    target: 'http://localhost:8080',
    configure(proxy) {
      proxy.on('proxyReq', proxyReq => proxyReq.removeHeader('origin'));
    }
  }
};

// 阶段2D-1：vue-cli3/webpack4 → Vite5（Vue3 + Vant4）
export default defineConfig({
  base: './',
  plugins: [vue()],
  resolve: {
    // 路由/组件存在无扩展名 import（webpack 时代习惯），补 .vue 解析
    extensions: ['.mjs', '.js', '.ts', '.jsx', '.tsx', '.json', '.vue'],
    alias: {
      '@': resolve(),
      core: resolve('core'),
      // tokens 单源：仓库根 design/tokens.css（DESIGN-2D §四.1）
      '@tokens': path.join(__dirname, '../design/tokens.css')
    }
  },
  server: {
    // 九键输入法的 「mall」= 「6255」
    port: 6255,
    proxy: apiProxy
  },
  preview: {
    // npm run preview 预览打包产物时同样需要反代，否则 /leomall/wx 会 404
    port: 6255,
    proxy: apiProxy
  },
  css: {
    preprocessorOptions: {
      scss: {
        // Sass 已弃用 legacy JS API（Deprecation Warning [legacy-js-api]），显式切到 modern-compiler API
        api: 'modern-compiler',
        additionalData(source, filename) {
          const f = filename.replace(/\\/g, '/');
          if (f.endsWith('_var.scss') || f.endsWith('_mixin.scss')) return source;
          return '@use "@/assets/scss/_var.scss" as *;\n@use "@/assets/scss/_mixin.scss" as *;\n' + source;
        }
      }
    }
  },
  build: {
    outDir: 'dist',
    assetsDir: 'static',
    sourcemap: false
  }
});