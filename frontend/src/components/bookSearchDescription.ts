interface BookDescriptionFields {
  aiReason?: string | null;
  summary300?: string | null;
  catchphrase?: string | null;
  summaryText?: string | null;
}

const DESCRIPTION_LIMIT = 90;

const toShortDescription = (text: string | null | undefined): string => {
  const normalized = (text ?? '')
    .replace(/【[起承転結]】/gu, ' ')
    .replace(/\s+/gu, ' ')
    .replace(/^[\s/／|｜]+/u, '')
    .trimEnd();
  const characters = Array.from(normalized);

  return characters.length > DESCRIPTION_LIMIT
    ? `${characters.slice(0, DESCRIPTION_LIMIT - 1).join('').trimEnd()}…`
    : normalized;
};

export const getShortCatchphrase = (text: string | null | undefined): string => {
  const withoutTags = (text ?? '')
    .replace(/<\/?([a-z][\w:-]*)(?:\s+(?:[^<>"']|"[^"]*"|'[^']*')*)?\s*\/?>/giu,
      (_, tag: string) => tag.toLowerCase() === 'br' ? ' ' : '')
    .replace(/^(?:\s*(?:【[^【】\r\n]*】|\[[^[\]\r\n]*\]|「(?:完訳|超訳)」(?=\s|[:：]|$))\s*[:：]?)+/u, '')
    .trim();

  return toShortDescription(withoutTags.replace(/^「([^「」]*)」$/u, '$1'));
};

export const getBookSearchDescription = (book: BookDescriptionFields): string =>
  book.aiReason?.trim()
  || toShortDescription(book.summary300)
  || toShortDescription(book.summaryText)
  || getShortCatchphrase(book.catchphrase)
  || '名作文学の世界へ。';

export const filterAiSearchBooks = <T extends { isOverseas?: boolean }>(
  books: T[],
  tab: 'all' | 'translation',
): T[] => tab === 'translation' ? books.filter(book => book.isOverseas === true) : books;
