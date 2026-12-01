(function (global) {
  'use strict';

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function parseFrontmatter(raw) {
    const text = String(raw || '').replace(/\r\n/g, '\n');
    const lines = text.split('\n');
    if (!lines.length || lines[0].trim() !== '---') {
      return { frontmatter: null, body: text };
    }
    let endIdx = -1;
    for (let i = 1; i < lines.length; i++) {
      if (lines[i].trim() === '---') {
        endIdx = i;
        break;
      }
    }
    if (endIdx === -1) {
      return { frontmatter: null, body: text };
    }
    const fmLines = lines.slice(1, endIdx);
    const fm = {};
    let currentListKey = null;

    for (const line of fmLines) {
      const listMatch = /^\s*-\s+(.*)$/.exec(line);
      if (listMatch && currentListKey) {
        if (!Array.isArray(fm[currentListKey])) fm[currentListKey] = [];
        fm[currentListKey].push(listMatch[1].trim().replace(/^['"]|['"]$/g, ''));
        continue;
      }
      const kvMatch = /^([A-Za-z0-9_.-]+)\s*:\s*(.*)$/.exec(line);
      if (!kvMatch) {
        currentListKey = null;
        continue;
      }
      const key = kvMatch[1];
      const val = kvMatch[2].trim();
      if (!val) {
        fm[key] = [];
        currentListKey = key;
      } else if (val.startsWith('[') && val.endsWith(']')) {
        const inner = val.slice(1, -1).trim();
        fm[key] = inner
          ? inner.split(',').map(s => s.trim().replace(/^['"]|['"]$/g, '')).filter(Boolean)
          : [];
        currentListKey = null;
      } else {
        fm[key] = val.replace(/^['"]|['"]$/g, '');
        currentListKey = null;
      }
    }
    return { frontmatter: fm, body: lines.slice(endIdx + 1).join('\n').replace(/^\n+/, '') };
  }

  function formatInline(escapedLine) {
    const codeTokens = [];
    let out = escapedLine.replace(/`([^`]+)`/g, (_, code) => {
      const idx = codeTokens.length;
      codeTokens.push(`<code class="md-inline-code">${code}</code>`);
      return `\x00ICODE${idx}\x00`;
    });

    // Obsidian / OKF wikilinks: [[target|alias]] or [[target]]
    out = out.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, rawTarget, rawAlias) => {
      const target = rawTarget.trim().replace(/^\/+|\/+$/g, '').replace(/\.md$/, '');
      const alias = (rawAlias || target.split('/').pop() || target).trim();
      return `<a href="#" class="wikilink" data-wikilink="${target}" title="${target}">${alias}</a>`;
    });

    // Standard Markdown links [label](url) — safe protocols + catalog .md links only
    out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, rawUrl) => {
      const url = rawUrl.trim();
      if (/^(https?:\/\/|#)/i.test(url)) {
        const targetAttr = /^https?:\/\//i.test(url) ? ' target="_blank" rel="noopener noreferrer"' : '';
        return `<a href="${url}" class="md-link"${targetAttr}>${label}</a>`;
      }
      if (/^(?:\.?\/)?(?:database|prism)\/[^\s]+\.md$/i.test(url)) {
        const docId = url.replace(/^\.\//, '').replace(/^\//, '').replace(/\.md$/i, '');
        return `<a href="#" class="wikilink" data-wikilink="${docId}" title="${docId}">${label}</a>`;
      }
      return `${label} (${url})`;
    });

    // Bold and italic
    out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    out = out.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, '$1<em>$2</em>');

    out = out.replace(/\x00ICODE(\d+)\x00/g, (_, idx) => codeTokens[Number(idx)] || '');
    return out;
  }

  function splitTableRow(line) {
    const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '');
    return trimmed.split('|').map(c => c.trim());
  }

  function isTableSeparator(line) {
    const trimmed = line.trim();
    if (!trimmed.includes('|')) return false;
    const cells = splitTableRow(trimmed);
    return cells.length > 0 && cells.every(c => /^:?-{2,}:?$/.test(c));
  }

  function renderMarkdownToHtml(raw) {
    const { body } = parseFrontmatter(raw);
    const cleanedBody = body.replace(/<!--\s*irides:enrichment:(?:start|end)\s*-->/g, '');

    // Extract fenced code blocks before escaping
    const codeBlocks = [];
    const withPlaceholders = cleanedBody.replace(/```([A-Za-z0-9_+-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = codeBlocks.length;
      const langBadge = lang ? `<span class="md-code-lang">${escapeHtml(lang)}</span>` : '';
      codeBlocks.push(
        `<pre class="md-code-block">${langBadge}<code>${escapeHtml(code.replace(/\n$/, ''))}</code></pre>`
      );
      return `\n\x00CODEBLOCK${idx}\x00\n`;
    });

    const lines = withPlaceholders.split('\n');
    const html = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i++;
        continue;
      }

      const cbMatch = /^\x00CODEBLOCK(\d+)\x00$/.exec(trimmed);
      if (cbMatch) {
        html.push(codeBlocks[Number(cbMatch[1])] || '');
        i++;
        continue;
      }

      if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
        html.push('<hr class="md-hr" />');
        i++;
        continue;
      }

      const hMatch = /^(#{1,6})\s+(.*)$/.exec(trimmed);
      if (hMatch) {
        const level = hMatch[1].length;
        html.push(`<h${level} class="md-h md-h${level}">${formatInline(escapeHtml(hMatch[2]))}</h${level}>`);
        i++;
        continue;
      }

      // GFM pipe table
      if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        const headers = splitTableRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes('|') && lines[i].trim() !== '') {
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        const th = headers.map(h => `<th>${formatInline(escapeHtml(h))}</th>`).join('');
        const tbody = rows
          .map(r => {
            const cells = headers.map((_, ci) => `<td>${formatInline(escapeHtml(r[ci] || ''))}</td>`).join('');
            return `<tr>${cells}</tr>`;
          })
          .join('');
        html.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${th}</tr></thead><tbody>${tbody}</tbody></table></div>`);
        continue;
      }

      // Blockquote
      if (/^>\s?/.test(trimmed)) {
        const quoteLines = [];
        while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
          quoteLines.push(formatInline(escapeHtml(lines[i].trim().replace(/^>\s?/, ''))));
          i++;
        }
        html.push(`<blockquote class="md-quote">${quoteLines.join('<br/>')}</blockquote>`);
        continue;
      }

      // Unordered list
      if (/^[-*+]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInline(escapeHtml(lines[i].trim().replace(/^[-*+]\s+/, '')))}</li>`);
          i++;
        }
        html.push(`<ul class="md-list">${items.join('')}</ul>`);
        continue;
      }

      // Ordered list
      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInline(escapeHtml(lines[i].trim().replace(/^\d+\.\s+/, '')))}</li>`);
          i++;
        }
        html.push(`<ol class="md-list md-olist">${items.join('')}</ol>`);
        continue;
      }

      // Paragraph
      const paraLines = [];
      while (
        i < lines.length &&
        lines[i].trim() !== '' &&
        !/^(#{1,6}\s+|[-*+]\s+|\d+\.\s+|>\s?|\x00CODEBLOCK|(-{3,}|\*{3,}|_{3,})$)/.test(lines[i].trim()) &&
        !(lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
      ) {
        paraLines.push(formatInline(escapeHtml(lines[i].trim())));
        i++;
      }
      if (paraLines.length) {
        html.push(`<p class="md-p">${paraLines.join(' ')}</p>`);
      } else {
        i++;
      }
    }

    return html.join('\n');
  }

  global.IridesMarkdown = {
    parseFrontmatter,
    renderMarkdownToHtml,
  };
})(window);
