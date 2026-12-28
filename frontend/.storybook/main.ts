import { readFile } from 'node:fs/promises';
import { xtermIntegrity } from '../build/xterm-integrity.mjs';
import type { StorybookConfig } from '@storybook/react-vite';
import tailwindcss from '@tailwindcss/vite';
import { fileURLToPath } from 'node:url';
import { readFonts } from '../build/package.mjs';

const config: StorybookConfig = {
  stories: ['../stories/**/*.stories.tsx'],
  framework: '@storybook/react-vite',
  addons: ['@storybook/addon-vitest'],
  core: { disableTelemetry: true, disableWhatsNewNotifications: true },
  // No generated prop tables: no docs addon shows them, Storybook 11 cannot read TypeScript 7.0, and
  // the older in-builder reader would bring back glob and the Babel toolchain as dependencies.
  features: { developmentModeForBuild: false, docgenServer: false },
  typescript: { reactDocgen: false },
  async previewHead(head) {
    const { css } = await readFonts(fileURLToPath(new URL('../../', import.meta.url)));
    // Storybook supplies head; readFonts embeds only repository-owned CSS and validated base64 font bytes.
    // nosemgrep: javascript.lang.security.html-in-template-string
    return `${head}<style>${css}</style>`;
  },
  async viteFinal(config) {
    const { mergeConfig } = await import('vite');
    const entry = fileURLToPath(new URL('../src/styles/tailwind.css', import.meta.url));
    return mergeConfig(config, {
      define: xtermIntegrity(),
      plugins: [
        {
          name: 'storybook-plan-utilities',
          enforce: 'pre',
          async load(id: string) {
            // Plan has no app route yet. Scan it only when Storybook builds the shared entry.
            if (id === entry) return `${await readFile(entry, 'utf8')}\n@source '../plan';\n`;
          },
        },
        tailwindcss(),
      ],
      // Late optimizer discovery invalidated first-story requests with a 504. Keep its browser entries explicit.
      optimizeDeps: {
        noDiscovery: true,
        include: [
          'react',
          'react-dom',
          'react-dom/client',
          'react/jsx-runtime',
          'react/jsx-dev-runtime',
          '@base-ui/react/accordion',
          '@base-ui/react/button',
          '@base-ui/react/checkbox',
          '@base-ui/react/collapsible',
          '@base-ui/react/popover',
          '@base-ui/react/preview-card',
          '@base-ui/react/radio',
          '@base-ui/react/radio-group',
          '@base-ui/react/select',
          '@base-ui/react/separator',
          '@base-ui/react/slider',
          '@base-ui/react/switch',
          '@base-ui/react/tabs',
          '@base-ui/react/tooltip',
          'react-icons/pi',
          '@base-ui/react/merge-props',
          '@base-ui/react/use-render',
          'class-variance-authority',
          'clsx',
          'tailwind-merge',
          'storybook/test',
          '@storybook/react-vite > @storybook/react > @storybook/react-dom-shim',
        ],
      },
      resolve: { alias: { '@': fileURLToPath(new URL('../src', import.meta.url)) } },
      server: { host: '127.0.0.1', cors: false, strictPort: true },
    });
  },
};
export default config;
