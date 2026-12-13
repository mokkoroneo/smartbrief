interface PaginationInput {
  text: string;
  charsPerLine: number;
  maxLines: number;
}

const prohibitedLineStart = new Set('、。，．・：；？！ゝゞーぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ）〕］｝〉》」』】”’');
const prohibitedLineEnd = new Set('（〔［｛〈《「『【“‘');

function wrapParagraph(paragraph: string, width: number, lines: string[]) {
  const chars = Array.from(paragraph);
  for (let start = 0; start < chars.length;) {
    let end = Math.min(start + width, chars.length);
    if (prohibitedLineStart.has(chars[end])) {
      if (prohibitedLineStart.has(chars[end + 1])) {
        while (end > start + 1 && prohibitedLineStart.has(chars[end])) end--;
      }
      if (prohibitedLineStart.has(chars[end])) end++;
    }
    while (end < chars.length && end > start + 1 && prohibitedLineEnd.has(chars[end - 1])) end--;

    lines.push(chars.slice(start, end).join(''));
    start = end;
  }
}

function skipEmptyLines(lines: string[], start: number) {
  while (lines[start] === '') start++;
  return start;
}

export function paginateBookReader({ text, charsPerLine, maxLines }: PaginationInput): string[] {
  if (!text.trim()) return [];

  const width = Number.isFinite(charsPerLine) ? Math.max(1, Math.floor(charsPerLine)) : 1;
  const capacity = Number.isFinite(maxLines) ? Math.max(1, Math.floor(maxLines)) : 1;
  const paragraphs = text.replace(/\r\n?/g, '\n').split('\n');
  const lines: string[] = [];
  for (const paragraph of paragraphs) {
    if (paragraph.trim()) wrapParagraph(paragraph, width, lines);
    else lines.push('');
  }

  const pages: string[] = [];
  for (let start = skipEmptyLines(lines, 0); start < lines.length;) {
    let end = Math.min(start + capacity, lines.length);
    while (end > start + 1) {
      // Boundary blanks belong to the next page, where leading blanks are skipped.
      const next = skipEmptyLines(lines, end);
      if (lines[end - 1] !== '' && !prohibitedLineStart.has(lines[next]?.trimStart()[0])) break;
      end--;
    }
    pages.push(lines.slice(start, end).join('\n'));
    start = skipEmptyLines(lines, end);
  }
  return pages;
}
