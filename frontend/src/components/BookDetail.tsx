import React, { useState, useEffect, useCallback, useMemo } from 'react';
import ReactMarkdown from 'react-markdown';
import { Link } from 'react-router-dom';
import remarkBreaks from 'remark-breaks';
import type { Root, RootContent } from 'mdast';
import Footer from './Footer';
import { theme } from '../theme';
import BookReader3D from './BookReader3D';
import { apiClient } from '../utils/apiClient';
import { useToast } from '../contexts/ToastContext';
import { useAuthStore } from '../store/authStore';

// --- 型定義 ---
interface BookDetailProps {
  bookId: string | undefined;
  onBack: () => void;
  onUpgrade: () => void;
}

interface SummarySection {
  title: string | null;
  content: string;
}

interface BookData {
  id: number;
  title: string;
  authorName: string;
  category?: string;
  catchphrase?: string;
  insight?: string;
  summaryText?: string | null;
  summary300?: string | null;
  hasDetailedSummary?: boolean;
  bodyText?: string;
  image_url?: string;
  aozoraUrl?: string;
  originalTitle?: string;
  locked?: boolean;
  translationRestricted?: boolean;
  edition?: {
    representativeWorkId: number;
    alternateEdition: boolean;
    editions: {
      workId: number;
      title: string;
      subtitle?: string | null;
      orthography?: string | null;
      translator?: string | null;
    }[];
  };
  series?: {
    title: string;
    episodes: {
      workId: number;
      episodeLabel?: string | null;
      title: string;
      hasSummary: boolean;
    }[];
  };
}

interface FavoriteResponse {
  isFavorite: boolean;
}

// --- ヘルパー関数 (純粋関数として分離) ---

/** テキストを【隅付き括弧】で見出しと本文に分割する */
const parseSummary = (text: string | undefined): SummarySection[] => {
  if (!text) return [];
  const [opening, ...parts] = text.split(/【([^】]+)】/);
  if (parts.length === 0) return [{ title: null, content: text }];

  const sections: SummarySection[] = [];
  if (opening.trim()) sections.push({ title: null, content: opening });
  for (let i = 0; i < parts.length; i += 2) {
    sections.push({ title: parts[i], content: parts[i + 1].trim() });
  }
  return sections;
};

/** キャッチコピーからタグを抽出する */
const parseCatchphrase = (text: string | undefined) => {
  if (!text) return { tag: null, text: null };
  const match = text.match(/^(【[^】]+】)\s*(.*)/);
  return match ? { tag: match[1], text: match[2] } : { tag: null, text: text };
};

/** Markdown 解析後のテキストに残った二連アスタリスクを除く。 */
const normalizeStrayBoldMarkers = (text: string): string =>
  text.replace(/(?<!\*)\*\*(?!\*)/g, '');

const remarkStripStrayBoldMarkers = () => (tree: Root) => {
  const stripTextMarkers = (node: Root | RootContent) => {
    if (node.type === 'text') {
      node.value = normalizeStrayBoldMarkers(node.value);
    } else if ('children' in node) {
      node.children.forEach(stripTextMarkers);
    }
  };

  stripTextMarkers(tree);
};

// --- サブコンポーネント ---

const SummaryMarkdown = ({ text, paragraphStyle }: { text: string; paragraphStyle: React.CSSProperties }) => {
  const { marginBottom, ...textStyle } = paragraphStyle;

  return (
    <div style={textStyle}>
      <ReactMarkdown
        remarkPlugins={[remarkBreaks, remarkStripStrayBoldMarkers]}
        skipHtml
        disallowedElements={['img']}
        components={{
          p: ({ children }) => <p style={{ marginBottom }}>{children}</p>,
          a: ({ href, title, children }) => (
            <a href={href} title={title} rel="noopener noreferrer">{children}</a>
          ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
};

const LoadingView = () => (
  <div style={styles.loadingContainer}>
    <div style={styles.spinner}></div>
    <p style={styles.loadingText}>紐解いております...</p>
  </div>
);

const LockScreen: React.FC<{ type: 'translation' | 'limit' | 'premium'; onUpgrade: () => void; isReader?: boolean }> = ({ type, onUpgrade, isReader = false }) => (
  <div style={styles.lockOverlay}>
    <div style={styles.lockCard}>
      <div style={{ fontSize: '32px', marginBottom: '10px' }}>🔒</div>
      <h3 style={styles.lockTitle}>
        {type === 'limit' ? '続きはプレミアムで' : 'プレミアム限定コンテンツ'}
      </h3>
      <p style={styles.lockText}>
        {type === 'translation'
          ? (isReader ? "この翻訳作品の全文を読むには\nプレミアムプランへの登録が必要です。" : "詳細な解説と要約を読むには\nプレミアムプランへの登録が必要です。")
          : type === 'premium'
            ? "この作品はプレミアム限定です。\n続きを読むにはプレミアムプランへの登録が必要です。"
            : "無料会員の閲覧上限に達しました。\n続きはプレミアムプランでお楽しみください。"
        }
      </p>
      <button style={styles.upgradeButton} onClick={onUpgrade}>
        プレミアムプランに登録する
      </button>
    </div>
  </div>
);

// --- メインコンポーネント ---

const BookDetail: React.FC<BookDetailProps> = ({ bookId, onBack, onUpgrade }) => {
  const { showToast } = useToast();
  const { isPremium, username, logout } = useAuthStore();
  const request = useMemo(() => ({ bookId, isPremium, username }), [bookId, isPremium, username]);

  // State
  const [book, setBook] = useState<BookData | null>(null);
  const [settledRequest, setSettledRequest] = useState<typeof request | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [limitReached, setLimitReached] = useState(false);
  const [isFavorite, setIsFavorite] = useState(false);
  const [favLoading, setFavLoading] = useState(false);
  const [viewMode, setViewMode] = useState<'summary' | 'full'>('summary');
  const [show3DReader, setShow3DReader] = useState(false);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [bookId]);

  // Handlers
  const fetchData = useCallback(async <T,>(
    endpoint: string,
    method = 'GET',
    isCurrent = () => true,
  ): Promise<T | null> => {
    const res = method === 'POST' ? await apiClient.post<T>(endpoint, {}) : await apiClient.get<T>(endpoint);

    if (res.ok) return res.data;

    if (res.status === 403) {
      if (isCurrent()) setLimitReached(true);
      return null;
    }

    showToast(res.message || '通信エラーが発生しました', 'error');
    if (res.status === 401) logout();
    return null;
  }, [logout, showToast]);

  // Data Fetching
  useEffect(() => {
    let isMounted = true;
    const { bookId } = request;
    if (!bookId) return;

    const loadData = async () => {
      setSettledRequest(null);
      setBook(null);
      setError(null);
      setLimitReached(false);
      setShow3DReader(false);
      try {
        const [bookData, favData] = await Promise.all([
          fetchData<BookData>(`/books/${bookId}`, 'GET', () => isMounted),
          fetchData<FavoriteResponse>(`/books/${bookId}/favorite`, 'GET', () => isMounted)
        ]);

        if (isMounted) {
          if (bookData) setBook(bookData);
          else throw new Error('本の情報を取得できませんでした');
          if (favData) setIsFavorite(favData.isFavorite);
        }
      } catch (err) {
        if (isMounted) setError((err as Error).message);
      } finally {
        if (isMounted) setSettledRequest(request);
      }
    };

    loadData();
    return () => { isMounted = false; };
  }, [request, fetchData]);

  const toggleFavorite = async () => {
    if (favLoading || !bookId) return;
    setFavLoading(true);
    const data = await fetchData<FavoriteResponse>(`/books/${bookId}/favorite`, 'POST');
    if (data) setIsFavorite(data.isFavorite);
    setFavLoading(false);
  };

  // --- UI Logic & Derived State ---

  // ローディング・上限・エラー判定
  if (!bookId) return null;
  // effect の実行前も、別の認証状態で取得した本文は描画しない。
  if (settledRequest !== request) return <LoadingView />;
  if (limitReached) {
    return (
      <div style={styles.errorContainer}>
        <LockScreen type="limit" onUpgrade={onUpgrade} />
        <button onClick={onBack} style={styles.backLink}>戻る</button>
      </div>
    );
  }
  if (error) return <div style={styles.errorContainer}><p>{error}</p><button onClick={onBack} style={styles.backLink}>戻る</button></div>;
  if (!book) return null;

  // メタデータ解析
  const isTranslation = book.category === 'Gutenberg' || book.category === 'TRANSLATION';
  const { tag: contentTag, text: displayCatchphrase } = parseCatchphrase(book.catchphrase);
  const isFullTranslation = contentTag?.includes('完訳');

  // ★★★ [重要] ロック判定ロジックの修正 ★★★
  // バックエンドの判定(book.locked)を基本としますが、
  // 「プレミアム会員(isPremium)ならば、絶対にロックしない」というルールを
  // フロントエンド側でも強制適用します（二重の安全策）。
  const shouldShowLock = book.locked === true && !isPremium;
  const isTranslationRestricted = book.translationRestricted === true;
  const isImmersiveReaderLocked = shouldShowLock || isTranslationRestricted;

  // 表示用データの準備
  const rawSummary = shouldShowLock
    ? (book.summary300 || book.summaryText)
    : (book.summaryText || book.summary300);
  let summarySections = parseSummary(rawSummary || "");

  // ロック時の要約表示制限（冒頭5行のみ）
  if (shouldShowLock && summarySections.length > 0) {
    const firstSection = summarySections[0];
    const previewLines = firstSection.content.split('\n').slice(0, 5).join('\n');
    summarySections = [{ ...firstSection, content: previewLines }];
  }

  // 本文データの準備
  const allReaderLines = (book.bodyText || "").split('\n');
  const displayedReaderLines = shouldShowLock ? allReaderLines.slice(0, 10) : allReaderLines;

  return (
    <div style={styles.wrapper}>
      <nav style={styles.navBar}>
        <button onClick={onBack} style={styles.backButton}>
          <span style={{ fontSize: '18px' }}>←</span> 書架に戻る
        </button>
        <div style={styles.navTitle}>{book.title}</div>
        <div style={{ width: '80px' }}></div>
      </nav>

      <main style={styles.paperContainer}>
        {/* Header Section */}
        <header style={styles.bookHeader}>
          <div style={styles.metaInfo}>
            <span style={styles.categoryLabel}>{isTranslation ? 'FOREIGN LITERATURE' : 'JAPANESE LITERATURE'}</span>
            {contentTag && <span style={styles.tagLabel}>{contentTag.replace(/[【】]/g, '')}</span>}
          </div>

          <h1 style={styles.title}>{book.title}</h1>
          <p style={styles.author}>著：{book.authorName}</p>
          {book.category === 'TRANSLATION' && (
            <div>
              {book.originalTitle && <span>原題：{book.originalTitle}</span>}
              {(book.aozoraUrl?.startsWith('https://fr.wikisource.org/wiki/') ||
                book.aozoraUrl?.startsWith('https://de.wikisource.org/wiki/') ||
                book.aozoraUrl?.startsWith('https://ru.wikisource.org/wiki/')) && (
                <a href={book.aozoraUrl} target="_blank" rel="noopener noreferrer" style={styles.externalButton}>
                  Wikisourceで原文を読む ↗
                </a>
              )}
            </div>
          )}

          <div style={styles.actionRow}>
            <button onClick={toggleFavorite} style={styles.favButton}>
              {isFavorite ? '❤️ お気に入り' : '🤍 お気に入り'}
            </button>

            {!!book.bodyText && (
              <button
                onClick={() => setShow3DReader(true)}
                style={styles.immersiveButton}
                disabled={isImmersiveReaderLocked}
              >
                <span style={{ marginRight: '5px' }}>📖</span>
                {isImmersiveReaderLocked ? 'プレミアム限定' : '没入モードで読む'}
              </button>
            )}
          </div>

          {displayCatchphrase && (
            <div style={styles.catchphraseBox}>
              <p style={styles.catchphraseText}>{displayCatchphrase}</p>
            </div>
          )}
        </header>

        {book.edition?.alternateEdition && (
          <p style={styles.summaryNote}>
            このページは別版です。{' '}
            <Link to={`/book/${book.edition.representativeWorkId}`}>代表版を開く</Link>
          </p>
        )}

        {/* Tabs */}
        <div style={styles.tabWrapper}>
          <button
            style={viewMode === 'summary' ? styles.activeTab : styles.tab}
            onClick={() => setViewMode('summary')}
          >
            解説・あらすじ
          </button>
          {(!!book.bodyText || book.aozoraUrl) && (
            <button
              style={viewMode === 'full' ? styles.activeTab : styles.tab}
              onClick={() => setViewMode('full')}
            >
              {isFullTranslation ? '全文を読む' : '本文を読む'}
            </button>
          )}
        </div>

        {/* Content Body */}
        <div style={styles.contentBody}>
          {viewMode === 'summary' ? (
            <>
              <div style={styles.textBlock}>
                {!shouldShowLock && !rawSummary && (
                  <p style={styles.summaryNote}>この作品の要約はまだ生成されていません</p>
                )}
                {!shouldShowLock && rawSummary && book.hasDetailedSummary !== true && (
                  <p style={styles.summaryNote}>※ 詳しい要約はまだ生成されていません（短いあらすじを表示しています）</p>
                )}
                {summarySections.map((section, idx) => (
                  <div key={idx} style={{ marginBottom: '40px' }}>
                    {(!shouldShowLock && section.title) && <h3 style={styles.sectionTitle}>{section.title}</h3>}
                    <SummaryMarkdown text={section.content} paragraphStyle={styles.paragraph} />
                  </div>
                ))}
              </div>

              {shouldShowLock && (
                <LockScreen type={isTranslation ? 'translation' : 'premium'} onUpgrade={onUpgrade} />
              )}
              {isTranslationRestricted && (
                <LockScreen type="translation" onUpgrade={onUpgrade} />
              )}

              {!shouldShowLock && !isTranslationRestricted && book.insight && (
                <div style={styles.insightBox}>
                  <h4 style={styles.insightTitle}>
                    <span style={{ marginRight: '8px' }}>💡</span>
                    {isTranslation ? '作品の背景・考察' : '編集者の考察メモ'}
                  </h4>
                  <SummaryMarkdown text={book.insight} paragraphStyle={styles.insightText} />
                </div>
              )}
            </>
          ) : (
            <>
              {book.bodyText ? (
                <div style={styles.textBlock}>
                  {displayedReaderLines.map((line, i) => (
                    line.trim() && <p key={i} style={styles.readerParagraph}>{line}</p>
                  ))}

                  {shouldShowLock ? (
                    <LockScreen type={isTranslation ? 'translation' : 'premium'} onUpgrade={onUpgrade} isReader />
                  ) : !isTranslationRestricted && (
                    <div style={styles.endMark}>― 完 ―</div>
                  )}
                </div>
              ) : (
                <div style={styles.externalLinkBox}>
                  <p>この作品は外部サイト（青空文庫）で閲覧できます。</p>
                  {book.aozoraUrl && (
                    <a href={book.aozoraUrl} target="_blank" rel="noopener noreferrer" style={styles.externalButton}>
                      青空文庫を開く ↗
                    </a>
                  )}
                </div>
              )}
              {isTranslationRestricted && (
                <LockScreen type="translation" onUpgrade={onUpgrade} isReader />
              )}
            </>
          )}
        </div>

        {book.edition && book.edition.editions.length > 0 && (
          <section style={styles.contentBody} aria-labelledby="edition-heading">
            <h2 id="edition-heading" style={styles.sectionTitle}>別版一覧</h2>
            <ul>
              {book.edition.editions.map(edition => (
                <li key={edition.workId}>
                  <Link to={`/book/${edition.workId}`} aria-current={edition.workId === book.id ? 'page' : undefined}>
                    {edition.title}{edition.subtitle && ` — ${edition.subtitle}`}
                  </Link>
                  {edition.orthography && `（${edition.orthography}）`}
                  {edition.translator && ` 訳 ${edition.translator}`}
                  {edition.workId === book.edition?.representativeWorkId && '（代表版）'}
                </li>
              ))}
            </ul>
          </section>
        )}
        {book.series && book.series.episodes.length > 0 && (
          <section style={styles.contentBody} aria-labelledby="series-heading">
            <h2 id="series-heading" style={styles.sectionTitle}>{book.series.title}の各話</h2>
            <ol>
              {book.series.episodes.map(episode => (
                <li key={episode.workId}>
                  <Link to={`/book/${episode.workId}`} aria-current={episode.workId === book.id ? 'page' : undefined}>
                    {episode.episodeLabel || episode.title}
                  </Link>
                  {episode.hasSummary && '（要約あり）'}
                </li>
              ))}
            </ol>
          </section>
        )}

        <footer style={styles.bookFooter}>
          {!shouldShowLock && rawSummary && (
            <div style={styles.footerItem}>
              <span style={styles.footerLabel}>読了目安</span>
              <span style={styles.footerValue}>{Math.max(1, Math.ceil(rawSummary.length / 500))}分</span>
            </div>
          )}
          <div style={styles.footerItem}>
            <a
              href={`https://www.amazon.co.jp/s?k=${encodeURIComponent(book.title + ' ' + book.authorName)}`}
              target="_blank" rel="noopener noreferrer"
              style={styles.amazonLink}
            >
              Amazonで原作を探す ↗
            </a>
          </div>
        </footer>
      </main>

      <div style={{ marginTop: '40px' }}>
        <Footer color={theme.colors.textSub} separatorColor={theme.colors.border} />
      </div>

      {show3DReader && book.bodyText && !isImmersiveReaderLocked && (
        <BookReader3D
          title={book.title}
          bodyText={book.bodyText}
          onClose={() => setShow3DReader(false)}
        />
      )}
    </div>
  );
};

// --- スタイル定義 ---
const styles: Record<string, React.CSSProperties> = {
  wrapper: { minHeight: '100vh', backgroundColor: theme.colors.background, color: theme.colors.textMain, fontFamily: theme.fonts.body, paddingBottom: '20px' },
  navBar: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '15px 20px', position: 'sticky', top: 0, zIndex: 100, backgroundColor: 'rgba(252, 249, 242, 0.95)', borderBottom: `1px solid ${theme.colors.border}`, backdropFilter: 'blur(5px)' },
  backButton: { background: 'none', border: 'none', cursor: 'pointer', color: theme.colors.textSub, fontSize: '14px', fontWeight: 'bold', display: 'flex', alignItems: 'center', gap: '5px', fontFamily: theme.fonts.heading },
  navTitle: { fontSize: '14px', fontWeight: 'bold', color: theme.colors.textMain, fontFamily: theme.fonts.heading, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: '60%' },
  paperContainer: { maxWidth: '720px', margin: '30px auto', backgroundColor: '#fff', borderRadius: '4px', boxShadow: '0 2px 5px rgba(0,0,0,0.05), 0 10px 30px rgba(0,0,0,0.08)', borderLeft: `6px solid ${theme.colors.primary}`, overflow: 'hidden', position: 'relative' },
  bookHeader: { padding: '60px 40px 40px', textAlign: 'center', backgroundImage: 'radial-gradient(circle at center, #fafafa 0%, #fff 100%)' },
  metaInfo: { display: 'flex', justifyContent: 'center', gap: '10px', marginBottom: '20px' },
  categoryLabel: { fontSize: '11px', letterSpacing: '0.15em', color: theme.colors.primary, fontWeight: 'bold', border: `1px solid ${theme.colors.primary}`, padding: '4px 8px', borderRadius: '2px' },
  tagLabel: { fontSize: '11px', color: '#fff', backgroundColor: theme.colors.accent, padding: '5px 8px', borderRadius: '2px', fontWeight: 'bold' },
  title: { fontFamily: theme.fonts.heading, fontSize: '36px', fontWeight: 'bold', color: theme.colors.textMain, marginBottom: '10px', lineHeight: '1.3' },
  author: { fontFamily: theme.fonts.heading, fontSize: '18px', color: theme.colors.textSub, marginBottom: '30px' },
  actionRow: { marginBottom: '30px', display: 'flex', justifyContent: 'center', gap: '15px', alignItems: 'center' },
  favButton: { background: 'transparent', border: `1px solid ${theme.colors.border}`, borderRadius: '20px', padding: '8px 20px', fontSize: '13px', color: theme.colors.textSub, cursor: 'pointer', transition: 'all 0.2s' },
  immersiveButton: { ...theme.ui.buttonPrimary, borderRadius: '30px', padding: '8px 24px', fontSize: '13px', display: 'flex', alignItems: 'center', boxShadow: '0 4px 12px rgba(30, 42, 74, 0.3)', transition: 'transform 0.2s', cursor: 'pointer' },
  catchphraseBox: { marginTop: '20px', padding: '20px', borderTop: `1px solid ${theme.colors.border}`, borderBottom: `1px solid ${theme.colors.border}` },
  catchphraseText: { fontFamily: theme.fonts.heading, fontSize: '18px', fontStyle: 'italic', color: theme.colors.textMain, lineHeight: '1.8' },
  tabWrapper: { display: 'flex', borderBottom: `1px solid ${theme.colors.border}`, backgroundColor: '#fafafa' },
  tab: { flex: 1, padding: '15px', border: 'none', background: 'transparent', color: theme.colors.textSub, fontFamily: theme.fonts.heading, fontSize: '15px', cursor: 'pointer', transition: '0.2s', borderBottom: '3px solid transparent' },
  activeTab: { flex: 1, padding: '15px', border: 'none', background: '#fff', color: theme.colors.primary, fontFamily: theme.fonts.heading, fontSize: '15px', fontWeight: 'bold', cursor: 'default', borderBottom: `3px solid ${theme.colors.primary}` },
  contentBody: { padding: '50px 40px', minHeight: '300px' },
  textBlock: {},
  sectionTitle: { fontFamily: theme.fonts.heading, fontSize: '20px', color: theme.colors.primary, marginBottom: '20px', borderBottom: `1px dotted ${theme.colors.border}`, paddingBottom: '5px', display: 'inline-block' },
  paragraph: { fontSize: '16px', lineHeight: '1.9', color: theme.colors.textMain, marginBottom: '1.5em', textAlign: 'justify' },
  summaryNote: { fontSize: '14px', lineHeight: '1.8', color: theme.colors.textSub, marginBottom: '1.5em' },
  readerParagraph: { fontSize: '18px', lineHeight: '2.2', fontFamily: theme.fonts.heading, color: '#222', marginBottom: '2em', textAlign: 'justify' },
  insightBox: { marginTop: '50px', padding: '30px', backgroundColor: '#f8f9fa', borderLeft: `4px solid ${theme.colors.accent}`, borderRadius: '0 4px 4px 0' },
  insightTitle: { fontSize: '16px', fontWeight: 'bold', color: theme.colors.textMain, marginBottom: '15px', display: 'flex', alignItems: 'center' },
  insightText: { fontSize: '15px', lineHeight: '1.8', color: '#444', marginBottom: '10px' },
  lockOverlay: { marginTop: '40px', padding: '40px 20px', textAlign: 'center', background: 'linear-gradient(to bottom, rgba(255,255,255,0) 0%, rgba(255,255,255,1) 30%)' },
  lockCard: { display: 'inline-block', padding: '30px', backgroundColor: '#fff', borderRadius: '8px', boxShadow: '0 10px 30px rgba(0,0,0,0.15)', border: `1px solid ${theme.colors.border}`, maxWidth: '400px' },
  lockTitle: { fontSize: '18px', fontWeight: 'bold', color: theme.colors.primary, marginBottom: '10px' },
  lockText: { fontSize: '14px', color: theme.colors.textSub, marginBottom: '20px', whiteSpace: 'pre-wrap' },
  upgradeButton: { ...theme.ui.buttonPrimary, borderRadius: '30px', padding: '12px 30px', fontSize: '15px' },
  bookFooter: { marginTop: '60px', padding: '30px 40px', borderTop: `1px solid ${theme.colors.border}`, display: 'flex', justifyContent: 'space-between', alignItems: 'center', backgroundColor: '#fafafa' },
  footerItem: { display: 'flex', flexDirection: 'column', gap: '5px' },
  footerLabel: { fontSize: '11px', color: theme.colors.textSub },
  footerValue: { fontSize: '14px', fontWeight: 'bold', color: theme.colors.textMain },
  amazonLink: { fontSize: '13px', color: theme.colors.primary, textDecoration: 'none', borderBottom: `1px solid ${theme.colors.primary}`, paddingBottom: '2px' },
  externalLinkBox: { textAlign: 'center', padding: '50px 20px', color: theme.colors.textSub },
  externalButton: { display: 'inline-block', marginTop: '15px', padding: '10px 20px', border: `1px solid ${theme.colors.border}`, borderRadius: '4px', textDecoration: 'none', color: theme.colors.textMain },
  endMark: { textAlign: 'center', marginTop: '60px', color: theme.colors.textSub, fontFamily: theme.fonts.heading, letterSpacing: '0.2em' },
  loadingContainer: { height: '80vh', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center' },
  spinner: { width: '40px', height: '40px', border: '3px solid #eee', borderTop: `3px solid ${theme.colors.primary}`, borderRadius: '50%', animation: 'spin 1s linear infinite' },
  loadingText: { marginTop: '20px', fontFamily: theme.fonts.heading, color: theme.colors.textSub },
  errorContainer: { padding: '50px', textAlign: 'center', color: theme.colors.error },
  backLink: { marginTop: '20px', background: 'none', border: 'none', textDecoration: 'underline', cursor: 'pointer', color: theme.colors.textSub },
};

export default BookDetail;
