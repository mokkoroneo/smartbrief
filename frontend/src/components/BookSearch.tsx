import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import Footer from './Footer';
import { theme } from '../theme';
import { apiClient } from '../utils/apiClient';
import { useToast } from '../contexts/ToastContext';
import { useAuthStore } from '../store/authStore';
import { filterAiSearchBooks, getBookSearchDescription } from './bookSearchDescription';

// --- 型定義 ---
interface Book {
  id: number;
  title: string;
  authorName: string;
  image_url?: string;
  highQuality?: boolean;
  catchphrase?: string | null;
  summary300?: string | null;
  summaryText?: string | null;
  aiReason?: string | null;
  isOverseas?: boolean;
  matchScore?: number;
  matchType?: 'EXACT_TITLE' | 'SEMANTIC' | null;
}

interface Author {
  name: string;
  file: string;
}

interface Suggestion {
  id: number;
  title: string;
  authorName: string;
}

interface BookSearchProps {
  onBookSelect: (id: number) => void;
}

interface BookCardItemProps {
  book: Book;
  onClick: () => void;
  index: number;
  isRanking?: boolean;
}

interface AuthorCardItemProps {
  author: Author;
  onClick: () => void;
}

const POPULAR_AUTHORS: Author[] = [
  // グループA: 幻想・ロマン
  { name: '宮沢 賢治', file: 'miyazawa_kenji.webp' },
  { name: '小川 未明', file: 'ogawa_mimei.webp' },
  { name: '泉 鏡花', file: 'izumi_kyoka.webp' },
  { name: '萩原 朔太郎', file: 'hagiwara_sakutarou.webp' },
  { name: '堀 辰雄', file: 'hori_tatsuo.webp' },
  { name: '中原 中也', file: 'nakahara_chuya.webp' },
  { name: '牧野 信一', file: 'makino_shinichi.webp' },
  { name: '豊島 与志雄', file: 'toyoshima_toshio.webp' },
  // グループB: 無頼・近代
  { name: '太宰 治', file: 'dazai_osamu.webp' },
  { name: '坂口 安吾', file: 'sakaguchi_ango.webp' },
  { name: '芥川 竜之介', file: 'akutagawa_ryunosuke.webp' },
  { name: '夏目 漱石', file: 'natsume_soseki.webp' },
  { name: '田山 録弥', file: 'tayama_rokuya.webp' },
  { name: '菊池 寛', file: 'kikuchi_kan.webp' },
  { name: '山本 周五郎', file: 'yamamoto_shugorou.webp' },
  // グループC: 科学・思想・芸術
  { name: '寺田 寅彦', file: 'terada_torahiko.webp' },
  { name: '中谷 宇吉郎', file: 'nakaya_ukichiro.webp' },
  { name: '北大路 魯山人', file: 'kitaooji_rosannzin.webp' },
  { name: '岡本 かの子', file: 'okamoto_kanoko.webp' },
  { name: '宮本 百合子', file: 'miyamoto_yuriko.webp' },
  { name: '伊藤 野枝', file: 'ito_noe.webp' },
  { name: '原 民喜', file: 'hara_tamiki.webp' },
  { name: '岸田 國士', file: 'kishida_kunio.webp' },
  { name: '折口 信夫', file: 'origuchi_nobuo.webp' },
  // グループD: エンタメ・ミステリー
  { name: '江戸川 乱歩', file: 'edogawa_ranpo.webp' },
  { name: '夢野 久作', file: 'yumeno_kyusaku.webp' },
  { name: '海野 十三', file: 'uno_juza.webp' },
  { name: '国枝 史郎', file: 'kunieda_shiro.webp' },
  { name: '久生 十蘭', file: 'hisao_juran.webp' },
  { name: '岡本 綺堂', file: 'okamoto_kido.webp' },
  { name: '野村 胡堂', file: 'nomura_kodou.webp' },
  { name: '吉川 英治', file: 'yoshikawa_eiji.webp' },
  { name: '坂本 竜馬', file: 'sakamoto_ryoma.webp' },
  { name: '永井 荷風', file: 'nagai_kafu.webp' },
  { name: '新美 南吉', file: 'niimi_nankichi.webp' },
  { name: '今野 大力', file: 'konno_dairiki.webp' },
  { name: '佐藤 垢石', file: 'sato_kaseki.webp' },
  { name: '田中 貢太郎', file: 'tanaka_koutarou.webp' },
];

const getCoverColor = (id: number) => {
  const colors = ['#FF9A9E', '#FECFEF', '#A18CD1', '#FBC2EB', '#8FD3F4', '#84FAB0', '#E0C3FC'];
  return colors[(id || 0) % colors.length];
};

// --- 通常のカード ---
const BookCardItem: React.FC<BookCardItemProps> = ({ book, onClick, index, isRanking = false }) => {
  const [isHovered, setIsHovered] = useState(false);
  const [failedImageUrl, setFailedImageUrl] = useState<string | null>(null);

  const cardStyle = {
    ...styles.bookCard,
    ...(isRanking ? styles.rankingCard : {}),
    ...(isHovered ? styles.bookCardHover : {}),
  };

  return (
    <div 
      style={cardStyle}
      onClick={onClick}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      {isRanking && <div style={styles.rankBadge}>{index + 1}</div>}

      <div style={styles.bookCover}>
         {book.image_url && failedImageUrl !== book.image_url ? (
           <img src={book.image_url} alt={book.title} onError={() => setFailedImageUrl(book.image_url ?? null)} style={{...styles.bookImage, ...(isHovered ? styles.bookImageHover : {})}} />
         ) : (
           <div style={{...styles.noImageCover, background: `linear-gradient(135deg, ${getCoverColor(book.id)} 0%, #fff 150%)`}}>
             <span style={{fontSize: isRanking ? '24px' : '40px'}}>📖</span>
           </div>
         )}
         <div style={styles.gradientOverlay}></div>
      </div>

      <div style={styles.bookInfo}>
        <h4 style={{...styles.bookTitle, fontSize: isRanking ? '12px' : '14px'}}>{book.title}</h4>
        <p style={{...styles.bookAuthor, fontSize: isRanking ? '10px' : '11px'}}>{book.authorName}</p>
        {!isRanking && book.highQuality && <span style={styles.hqBadge}>✨ Pro</span>}
      </div>
    </div>
  );
};

// ✅ 最終形態：AIの推薦理由を最優先で表示するリッチカード
const RichBookCardItem: React.FC<BookCardItemProps> = ({ book, onClick }) => {
  const [isHovered, setIsHovered] = useState(false);
  const [failedImageUrl, setFailedImageUrl] = useState<string | null>(null);

  const description = getBookSearchDescription(book);
    
  const isExactTitle = book.matchType === 'EXACT_TITLE';
  // ★ マッチ度をパーセンテージ表示（スコアが0.85なら 85%）
  const matchPercent = !isExactTitle && book.matchScore ? Math.round(book.matchScore * 100) : null;

  return (
    <div 
      style={{ ...styles.richCard, ...(isHovered ? styles.richCardHover : {}) }}
      onClick={onClick}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      <div style={styles.richCover}>
         {book.image_url && failedImageUrl !== book.image_url ? (
           <img src={book.image_url} alt={book.title} onError={() => setFailedImageUrl(book.image_url ?? null)} style={styles.bookImage} />
         ) : (
           <div style={{...styles.noImageCover, background: `linear-gradient(135deg, ${getCoverColor(book.id)} 0%, #fff 150%)`}}>
             <span style={{fontSize: '32px'}}>📖</span>
           </div>
         )}
      </div>

      <div style={styles.richInfo}>
        <div style={{display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '8px'}}>
          <span style={styles.aiMatchBadge}>{isExactTitle ? '邦題完全一致' : '✨ AIマッチ'}</span>
          {/* ★ マッチ度を表示 */}
          {matchPercent && <span style={{fontSize: '11px', color: theme.colors.textSub, fontWeight: 'bold'}}>{matchPercent}% マッチ</span>}
        </div>
        
        <h4 style={styles.richTitle}>{book.title}</h4>
        <p style={styles.richAuthor}>{book.authorName}</p>
        {/* 本物のAIデータがここで3行表示される */}
        <p style={styles.richDesc}>{description}</p>
      </div>
    </div>
  );
};

const AuthorCardItem: React.FC<AuthorCardItemProps> = ({ author, onClick }) => {
  const [isHovered, setIsHovered] = useState(false);

  return (
    <div 
      style={{
        ...styles.bookCard,
        minWidth: '120px', maxWidth: '120px', flexShrink: 0, scrollSnapAlign: 'start', marginRight: '15px',
        ...(isHovered ? styles.bookCardHover : {})
      } as React.CSSProperties}
      onClick={onClick}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      <div style={styles.bookCover}>
         <img 
             src={`https://assets.smartbrief.jp/${author.file}`} 
             alt={author.name} 
             style={{...styles.bookImage, ...(isHovered ? styles.bookImageHover : {})}} 
         />
         <div style={styles.gradientOverlay}></div>
      </div>
      <div style={styles.bookInfo}>
        <p style={{...styles.bookAuthor, fontSize: '10px', color: '#ccc', marginBottom: '2px'}}>作家</p>
        <h4 style={{...styles.bookTitle, fontSize: '13px'}}>{author.name}</h4>
      </div>
    </div>
  );
};

// --- メインコンポーネント ---
const BookSearch: React.FC<BookSearchProps> = ({ onBookSelect }) => {
  const { showToast } = useToast();
  const { logout } = useAuthStore(); 
  
  const [searchParams, setSearchParams] = useSearchParams();
  const activeTab = searchParams.get('type') === 'translation' ? 'translation' : 'all';
  const [query, setQuery] = useState(() =>
    activeTab === 'all' && searchParams.get('genre') ? '' : searchParams.get('q') || ''
  );
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [books, setBooks] = useState<Book[]>([]);
  const [pendingRequest, setPendingRequest] = useState<'ai' | 'search' | 'append' | null>(null);
  const [error, setError] = useState<string | null>(null);
  
  const [offset, setOffset] = useState(0);
  const [hasMore, setHasMore] = useState(true);
  const [currentSearchType, setCurrentSearchType] = useState<string | null>(null); 
  const [lastSearchWord, setLastSearchWord] = useState('');
  const [rankingBooks, setRankingBooks] = useState<Book[] | null>(null);

  const [searchMode, setSearchMode] = useState<'keyword' | 'ai'>('keyword');
  const isAiResult = currentSearchType === 'ai';
  const isSearching = pendingRequest === 'search' || pendingRequest === 'ai';

  const LIMIT = 50; 
  const previousUrlQuery = useRef<string | null>(null);
  const aiFilterNavigation = useRef<string | null>(null);
  
  const rankingScrollRef = useRef<HTMLDivElement | null>(null);
  const authorScrollRef = useRef<HTMLDivElement | null>(null);
  const latestRequestId = useRef(0);

  const fetchData = useCallback(async <T,>(endpoint: string, requestId?: number): Promise<T | null> => {
    const res = await apiClient.get<T>(endpoint);
    if (requestId !== undefined && requestId !== latestRequestId.current) return null;
    if (res.ok) return res.data;
    showToast(res.message || 'データ取得エラー', 'error');
    if (res.status === 401) logout();
    return null;
  }, [logout, showToast]);

  useEffect(() => {
    fetchData<Book[]>('/books/ranking?limit=20').then(data => setRankingBooks(data || []));
  }, [fetchData]);

  useEffect(() => () => { latestRequestId.current += 1; }, []);

  const fetchBooks = async (type: string, word: string | null, newOffset: number, isAppend = false) => {
    if (type !== 'translation' && !word) return;
    if (type === 'ai' && isAppend) return;

    const requestId = ++latestRequestId.current;
    setPendingRequest(isAppend ? 'append' : type === 'ai' ? 'ai' : 'search');
    setError(null);

    try {
      let url = '';
      const encodedWord = encodeURIComponent(word || '');

      if (type === 'ai') {
          url = `/books/search/ai?q=${encodedWord}`;
      } else {
          const params = `limit=${LIMIT}&offset=${newOffset}&sort=length_desc`;
          if (type === 'text') url = `/books/search?q=${encodedWord}&${params}`;
          else if (type === 'genre') url = `/books/search/genre?q=${encodedWord}&${params}`;
          else if (type === 'translation') url = `/books/search?type=translation&${params}`;
      }

      const data = await fetchData<Book[]>(url, requestId);
      if (requestId !== latestRequestId.current) return;
      if (!data) throw new Error('検索エラー');

      if (isAppend) {
        setBooks(prev => {
          const seenIds = new Set<number>();
          return [...prev, ...data].filter(book => {
            if (seenIds.has(book.id)) return false;
            seenIds.add(book.id);
            return true;
          });
        });
      } else {
        setBooks(data);
      }

      setHasMore(data.length === LIMIT);
      setOffset(newOffset);
      setCurrentSearchType(type);
      setLastSearchWord(word || '');

    } catch {
      if (requestId === latestRequestId.current) setError('検索中にエラーが発生しました。');
    } finally {
      if (requestId === latestRequestId.current) setPendingRequest(null);
    }
  };

  const executeSearch = (searchWord: string) => {
    if (!searchWord || !searchWord.trim()) return;
    setQuery(searchWord);
    setSuggestions([]); setShowSuggestions(false);
    if (searchMode === 'keyword' && activeTab === 'translation') {
      const nextParams = new URLSearchParams(searchParams);
      nextParams.delete('type');
      nextParams.delete('genre');
      nextParams.set('q', searchWord);
      setSearchParams(nextParams, { replace: true });
      return;
    }

    const type = searchMode === 'ai' ? 'ai' : 'text';
    fetchBooks(type, searchWord, 0, false);
    
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const stopUpdatingResults = () => {
    latestRequestId.current += 1;
    setPendingRequest(null);
    setError(null);
    setHasMore(false);
  };

  const handleTabChange = (tab: 'all' | 'translation') => {
    if (tab === activeTab) return;

    const nextParams = new URLSearchParams(searchParams);
    if (tab === 'translation') {
      nextParams.set('type', 'translation');
      nextParams.delete('genre');
    } else {
      nextParams.delete('type');
    }
    if (pendingRequest === 'ai' || (isAiResult && pendingRequest === null)) {
      aiFilterNavigation.current = nextParams.toString();
    }
    setSearchParams(nextParams, { replace: true });
  };

  const handleModeChange = (mode: 'keyword' | 'ai') => {
    if (mode === searchMode) return;
    setSearchMode(mode);
    setQuery('');
    setSuggestions([]);
    setShowSuggestions(false);
    stopUpdatingResults();
  };

  const loadMore = () => {
    if (!hasMore || pendingRequest || !currentSearchType || currentSearchType === 'ai') return;
    fetchBooks(currentSearchType, lastSearchWord, offset + LIMIT, true);
  };

  useEffect(() => {
    // AI検索結果は、タブだけを切り替えたときも取得済みの候補を使う。
    const filterParams = aiFilterNavigation.current;
    aiFilterNavigation.current = null;
    if (searchParams.toString() === filterParams) return;

    const genreQuery = searchParams.get('genre');
    if (activeTab === 'translation' && searchParams.has('genre')) {
      const nextParams = new URLSearchParams(searchParams);
      nextParams.delete('genre');
      setSearchParams(nextParams, { replace: true });
      return;
    }

    const urlQuery = searchParams.get('q');
    const textQuery = (activeTab === 'all' && genreQuery) || !urlQuery?.trim() ? null : urlQuery;
    if (textQuery !== previousUrlQuery.current || (activeTab === 'all' && genreQuery)) {
      setQuery(textQuery || '');
    }
    previousUrlQuery.current = textQuery;
    setSuggestions([]);
    setShowSuggestions(false);

    if (activeTab === 'translation') {
      fetchBooks('translation', null, 0);
    } else if (genreQuery) {
      fetchBooks('genre', genreQuery, 0);
    } else if (textQuery) {
      fetchBooks(searchMode === 'ai' ? 'ai' : 'text', textQuery, 0);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } else {
      stopUpdatingResults();
      setBooks([]);
      setCurrentSearchType(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const resultsMatchTab = isAiResult || (currentSearchType === 'translation') === (activeTab === 'translation');
  const visibleBooks = isAiResult ? filterAiSearchBooks(books, activeTab) : books;
  const isAiTranslationTab = isAiResult && activeTab === 'translation';

  const handleSearchSubmit = (e: React.FormEvent) => { e.preventDefault(); executeSearch(query); };

  useEffect(() => {
    if (searchMode === 'ai') { setSuggestions([]); return; }
    if (!query || !query.trim() || query.startsWith('ジャンル:')) { setSuggestions([]); return; }

    const timer = setTimeout(async () => {
        try {
            const encodedQ = encodeURIComponent(query.trim());
            const res = await apiClient.get<Suggestion[]>(`/books/suggest?q=${encodedQ}`);
            if (res.ok && res.data) {
                 setSuggestions(res.data); 
                 setShowSuggestions(true);
            }
        } catch (e) {
            console.error("Suggestion silent error:", e);
        }
    }, 300);

    return () => clearTimeout(timer);
  }, [query, searchMode]);

  const scrollContainer = (ref: React.RefObject<HTMLDivElement | null>, direction: 'left' | 'right') => {
    if (ref.current) {
      const amount = 300;
      ref.current.scrollBy({ left: direction === 'left' ? -amount : amount, behavior: 'smooth' });
    }
  };

  return (
    <div style={styles.container}>
      <div style={styles.headerArea}>
        <h2 style={styles.heading}>📚 蔵書検索</h2>
        <p style={styles.subText}>AIが要約した名作文学の世界へ</p>
      </div>

      {activeTab === 'all' && !query && (rankingBooks === null || rankingBooks.length > 0) && (
        <div style={{marginBottom: '50px'}}>
          <h3 style={styles.sectionTitle}>👑 今週の人気ランキング</h3>
          <div style={{position: 'relative'}}>
            <button style={{...styles.scrollButton, left: '-20px'}} onClick={() => scrollContainer(rankingScrollRef, 'left')}>&#10094;</button>
            <div ref={rankingScrollRef} style={styles.horizontalScroll} aria-busy={rankingBooks === null}>
              {rankingBooks === null ? (
                Array.from({ length: 8 }, (_, i) => (
                  <div key={i} aria-hidden="true" style={{ ...styles.bookCard, ...styles.rankingCard, ...styles.rankingSkeleton }} />
                ))
              ) : (
                rankingBooks.map((book, i) => (
                  <BookCardItem key={`rank-${i}`} book={book} index={i} onClick={() => onBookSelect(book.id)} isRanking={true} />
                ))
              )}
            </div>
            <button style={{...styles.scrollButton, right: '-20px'}} onClick={() => scrollContainer(rankingScrollRef, 'right')}>&#10095;</button>
          </div>
        </div>
      )}

      {activeTab === 'all' && !query && (
        <div style={{marginBottom: '50px'}}>
          <h3 style={styles.sectionTitle}>✒️ 人気作家から探す</h3>
          <div style={{position: 'relative'}}>
            <button style={{...styles.scrollButton, left: '-20px'}} onClick={() => scrollContainer(authorScrollRef, 'left')}>&#10094;</button>
            <div ref={authorScrollRef} style={styles.horizontalScroll}>
              {POPULAR_AUTHORS.map((author, i) => (
                <AuthorCardItem key={`auth-${i}`} author={author} onClick={() => executeSearch(author.name)} />
              ))}
            </div>
            <button style={{...styles.scrollButton, right: '-20px'}} onClick={() => scrollContainer(authorScrollRef, 'right')}>&#10095;</button>
          </div>
        </div>
      )}
      
      <div style={styles.toggleContainer}>
          <button style={searchMode === 'keyword' ? styles.toggleActive : styles.toggle} onClick={() => handleModeChange('keyword')}>キーワード検索</button>
          <button style={searchMode === 'ai' ? styles.toggleActiveAi : styles.toggle} onClick={() => handleModeChange('ai')}>✨ AI感情検索</button>
      </div>

      <form onSubmit={handleSearchSubmit} style={styles.form}>
        <div style={styles.inputWrapper}>
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onFocus={() => query && !query.startsWith('ジャンル:') && searchMode !== 'ai' && setShowSuggestions(true)}
            onBlur={() => setTimeout(() => setShowSuggestions(false), 200)}
            placeholder={searchMode === 'ai' ? "例：切なくて涙が出るような物語、勇気が湧いてくる話" : "作品名・作家名で検索..."}
            style={styles.input}
          />
          {showSuggestions && suggestions.length > 0 && searchMode !== 'ai' && (
            <ul style={styles.suggestionList}>
              {suggestions.map((item, i) => (
                <li key={i} style={styles.suggestionItem} onMouseDown={() => {setQuery(item.title); setSuggestions([]); onBookSelect(item.id);}}>
                  <span style={styles.suggestionTitle}>{item.title}</span>
                  <span style={styles.suggestionAuthor}>{item.authorName}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <button type="submit" style={styles.button}>検索</button>
      </form>

      {searchMode === 'ai' && !query && (
          <p style={styles.aiHint}>
              ※ AI検索では、作品の「雰囲気」や「読後の感情」を入力して検索できます。<br/>
              単語ではなく、文章で入力すると精度が上がります。
          </p>
      )}

      <div style={styles.tabWrapper}>
          <button style={activeTab === 'all' ? styles.activeTabBtn : styles.tabBtn} onClick={() => handleTabChange('all')}>すべて</button>
          <button style={activeTab === 'translation' ? styles.activeTabBtn : styles.tabBtn} onClick={() => handleTabChange('translation')}>🌍 海外翻訳作品</button>
          <span role="status" style={styles.updateStatus}>{isSearching ? '更新中…' : ''}</span>
      </div>

      {error && <p style={styles.error}>{error}</p>}

      <div aria-busy={pendingRequest !== null} style={{marginBottom: '40px'}}>
        {resultsMatchTab && visibleBooks.length > 0 ? (
          <>
            <div style={isAiResult ? styles.richGrid : styles.grid}>
              {visibleBooks.map((book, i) => (
                isAiResult
                  ? <RichBookCardItem key={`${book.id}-${i}`} book={book} onClick={() => onBookSelect(book.id)} index={i} />
                  : <BookCardItem key={`${book.id}-${i}`} book={book} index={i} onClick={() => onBookSelect(book.id)} />
              ))}
            </div>
            {hasMore && currentSearchType !== 'ai' && (
              <div style={{textAlign: 'center', marginTop: '40px'}}>
                <button onClick={loadMore} disabled={pendingRequest !== null} style={styles.loadMoreButton}>{pendingRequest === 'append' ? '読み込み中...' : 'もっと見る'}</button>
              </div>
            )}
          </>
        ) : ( 
          resultsMatchTab && !isSearching && currentSearchType && !error && (
            <div style={styles.emptyState}>
              <div style={{fontSize: '48px', marginBottom: '10px'}}>🤔</div>
              <p style={styles.noResult}>{isAiTranslationTab ? '海外翻訳作品では該当する作品が見つかりませんでした' : '本が見つかりませんでした'}</p>
              {isAiTranslationTab && (
                <button type="button" style={styles.tabBtn} onClick={() => handleTabChange('all')}>すべての作品を表示</button>
              )}
            </div>
          )
        )}
      </div>

      <Footer color={theme.colors.textSub} separatorColor={theme.colors.border} />
    </div>
  );
};

// --- Styles ---
const styles: Record<string, React.CSSProperties> = {
  container: { maxWidth: '1000px', margin: '0 auto', padding: '40px 20px', fontFamily: theme.fonts.body, color: theme.colors.textMain, backgroundColor: theme.colors.background },
  headerArea: { textAlign: 'center', marginBottom: '40px' },
  heading: { fontSize: '28px', color: theme.colors.primary, marginBottom: '10px', fontWeight: 'bold', fontFamily: theme.fonts.heading },
  subText: { color: theme.colors.textSub, fontSize: '14px', letterSpacing: '1px' },
  sectionTitle: { fontSize: '18px', color: theme.colors.primary, marginBottom: '20px', fontWeight: 'bold', fontFamily: theme.fonts.heading },
  toggleContainer: { display: 'flex', justifyContent: 'center', gap: '10px', marginBottom: '20px' },
  toggle: { padding: '8px 20px', borderRadius: '25px', border: 'none', background: '#e2e8f0', cursor: 'pointer', color: '#64748b', fontWeight: 'bold', fontSize: '13px', transition: '0.2s' },
  toggleActive: { padding: '8px 20px', borderRadius: '25px', border: 'none', background: theme.colors.primary, cursor: 'default', color: '#fff', fontWeight: 'bold', boxShadow: '0 2px 5px rgba(0,0,0,0.1)', fontSize: '13px' },
  toggleActiveAi: { padding: '8px 20px', borderRadius: '25px', border: 'none', background: 'linear-gradient(135deg, #667eea 0%, #764ba2 100%)', cursor: 'default', color: '#fff', fontWeight: 'bold', boxShadow: '0 4px 10px rgba(118, 75, 162, 0.4)', fontSize: '13px' },
  aiHint: { fontSize: '12px', color: theme.colors.textSub, marginTop: '-20px', marginBottom: '30px', textAlign: 'center', lineHeight: '1.6' },
  form: { display: 'flex', gap: '0px', marginBottom: '30px', maxWidth: '600px', margin: '0 auto 30px auto', position: 'relative' },
  inputWrapper: { flex: 1, position: 'relative', minWidth: 0 },
  input: { width: '100%', padding: '14px 20px', fontSize: '16px', border: `1px solid ${theme.colors.border}`, borderRadius: '4px', outline: 'none', backgroundColor: '#fff', transition: 'border-color 0.2s', fontFamily: theme.fonts.body, boxSizing: 'border-box' },
  button: { ...theme.ui.buttonPrimary, borderRadius: '4px', fontWeight: 'bold', flexShrink: 0, whiteSpace: 'nowrap', minWidth: '80px', padding: '0 24px', display: 'flex', alignItems: 'center', justifyContent: 'center' },
  
  // 通常グリッド
  grid: { display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(140px, 1fr))', gap: '20px' },
  // ★ AI検索用のリッチグリッド（1行に1〜2列）
  richGrid: { display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))', gap: '20px', alignItems: 'start' },

  horizontalScroll: { display: 'flex', overflowX: 'auto', padding: '10px 5px 20px 5px', scrollSnapType: 'x mandatory', scrollBehavior: 'smooth', scrollbarWidth: 'none' },
  
  // 通常カード
  bookCard: { position: 'relative', backgroundColor: '#2b2222', borderRadius: '4px', boxShadow: '0 4px 10px rgba(0,0,0,0.1)', cursor: 'pointer', transition: 'transform 0.3s ease', overflow: 'hidden', aspectRatio: '2 / 3' },
  rankingCard: { minWidth: '120px', maxWidth: '120px', flexShrink: 0, scrollSnapAlign: 'start', marginRight: '15px' },
  rankingSkeleton: { backgroundColor: theme.colors.border, cursor: 'default' },
  bookCardHover: { transform: 'translateY(-5px)', boxShadow: '0 15px 30px rgba(0,0,0,0.2)' },
  
  // ★ AI検索用のリッチカードスタイル
  richCard: { display: 'flex', backgroundColor: '#fff', borderRadius: '8px', boxShadow: '0 4px 15px rgba(0,0,0,0.05)', cursor: 'pointer', transition: 'transform 0.3s ease', overflow: 'hidden', border: `1px solid ${theme.colors.border}` },
  richCardHover: { transform: 'translateY(-3px)', boxShadow: '0 10px 25px rgba(0,0,0,0.1)' },
  richCover: { width: '100px', height: '150px', flexShrink: 0, position: 'relative' },
  richInfo: { 
  flex: 1, 
  minWidth: 0, // ★重要: これがないとFlexbox内でテキストが折り返さない
  padding: '15px', 
  display: 'flex', 
  flexDirection: 'column', 
  justifyContent: 'center' 
  },
  aiMatchBadge: { fontSize: '10px', backgroundColor: '#5568d8', backgroundImage: 'linear-gradient(135deg, #5568d8 0%, #764ba2 100%)', color: '#fff', fontWeight: 'bold', padding: '2px 8px', borderRadius: '12px', border: '1px solid #764ba2', alignSelf: 'flex-start', marginBottom: '8px' },
  richTitle: { margin: '0 0 5px 0', fontSize: '15px', fontWeight: 'bold', color: theme.colors.primary, fontFamily: theme.fonts.heading },
  richAuthor: { margin: '0 0 8px 0', fontSize: '12px', color: theme.colors.textSub },
  richDesc: { 
    margin: 0,
    fontSize: '11px',
    lineHeight: '1.6',
    color: '#555',
    whiteSpace: 'pre-wrap',
    overflowWrap: 'anywhere',
    display: '-webkit-box',
    WebkitBoxOrient: 'vertical',
    WebkitLineClamp: 3,
    overflow: 'hidden',
  },

  bookCover: { height: '100%', width: '100%', position: 'relative', overflow: 'hidden' },
  bookImage: { width: '100%', height: '100%', objectFit: 'cover', transition: 'transform 0.5s ease' },
  bookImageHover: { transform: 'scale(1.05)' },
  noImageCover: { width: '100%', height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' },
  gradientOverlay: { position: 'absolute', bottom: 0, left: 0, width: '100%', height: '70%', background: 'linear-gradient(to top, rgba(0,0,0,0.9) 0%, transparent 100%)', pointerEvents: 'none' },
  bookInfo: { position: 'absolute', bottom: 0, left: 0, width: '100%', padding: '10px', boxSizing: 'border-box', zIndex: 2 },
  bookTitle: { margin: '0 0 4px 0', fontWeight: 'bold', color: '#fff', lineHeight: '1.4', textShadow: '0 2px 4px rgba(0,0,0,0.8)', fontFamily: theme.fonts.heading },
  bookAuthor: { margin: 0, color: 'rgba(255,255,255,0.8)' },
  hqBadge: { marginTop: '4px', fontSize: '10px', backgroundColor: theme.colors.accent, color: '#fff', padding: '2px 6px', borderRadius: '2px', display: 'inline-block' },
  rankBadge: { position: 'absolute', top: 0, left: 0, width: '24px', height: '24px', backgroundColor: theme.colors.accent, color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: '12px', fontWeight: 'bold', zIndex: 10 },
  scrollButton: { position: 'absolute', top: '50%', transform: 'translateY(-50%)', width: '36px', height: '36px', borderRadius: '50%', backgroundColor: 'rgba(255,255,255,0.9)', border: 'none', boxShadow: '0 2px 5px rgba(0,0,0,0.2)', display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', zIndex: 20, color: theme.colors.primary },
  loadMoreButton: { ...theme.ui.buttonPrimary, padding: '10px 30px', borderRadius: '30px', backgroundColor: 'transparent', color: theme.colors.primary, border: `1px solid ${theme.colors.primary}` },
  tabWrapper: { display: 'flex', justifyContent: 'center', gap: '15px', marginBottom: '30px', position: 'relative' },
  updateStatus: { position: 'absolute', top: '100%', marginTop: '6px', fontSize: '13px', color: theme.colors.textSub },
  tabBtn: { padding: '8px 20px', borderRadius: '20px', border: `1px solid ${theme.colors.border}`, backgroundColor: 'transparent', color: theme.colors.textSub, cursor: 'pointer', fontSize: '14px' },
  activeTabBtn: { padding: '8px 20px', borderRadius: '20px', border: 'none', backgroundColor: theme.colors.primary, color: '#fff', cursor: 'pointer', fontWeight: 'bold', fontSize: '14px' },
  suggestionList: { position: 'absolute', top: '100%', left: 0, right: 0, backgroundColor: 'white', borderRadius: '4px', listStyle: 'none', padding: '5px 0', margin: '5px 0 0 0', zIndex: 1000, boxShadow: '0 4px 15px rgba(0,0,0,0.1)', border: `1px solid ${theme.colors.border}` },
  suggestionItem: { padding: '10px 15px', cursor: 'pointer', display: 'flex', justifyContent: 'space-between', borderBottom: `1px solid ${theme.colors.border}` },
  suggestionTitle: { fontWeight: 'bold', color: theme.colors.textMain },
  suggestionAuthor: { fontSize: '12px', color: theme.colors.textSub },
  error: { color: theme.colors.error, textAlign: 'center' },
  emptyState: { textAlign: 'center', padding: '60px', color: theme.colors.textSub },
  noResult: { fontSize: '18px', fontWeight: 'bold', marginBottom: '10px', color: theme.colors.primary },
};

export default BookSearch;
