import React, { useRef, useState, useEffect, useMemo, ReactNode } from 'react';
import HTMLFlipBook from 'react-pageflip';
import { paginateBookReader } from './bookReaderPagination';

type FlipBookProps = Omit<React.ComponentProps<typeof HTMLFlipBook>, 'ref'>;
type FlipBookHandle = {
  pageFlip: () => {
    destroy: () => void;
    getUI: () => { getWrapper: () => HTMLElement; touchPoint: unknown };
    userStop: (position: { x: number; y: number }, isSwipe: boolean) => void;
  } | undefined;
};

// react-pageflip supplies defaults for the settings that its declarations require.
const FlipBook = HTMLFlipBook as React.ExoticComponent<
  Partial<FlipBookProps> & Pick<FlipBookProps, 'width' | 'height' | 'children'>
  & React.RefAttributes<FlipBookHandle>
>;

// --- 1. 型定義 ---
interface BookReader3DProps {
  title: string;
  bodyText: string;
  onClose: () => void;
}

interface PageProps {
  number: string | number;
  title: string;
  isCover?: boolean;
  isBackCover?: boolean;
  fontSize?: number;
  lineHeight?: number;
  isMobile?: boolean;
  children?: ReactNode;
}

interface BookSettings {
  width: number;
  height: number;
  fontSize: number;
  lineHeight: number;
  charsPerLine: number;
  maxLines: number;
  isMobile: boolean;
}

const pagePadding = 25;
const pageBorder = 1;
const textHorizontalPadding = 5;
const textTopPadding = 10;
const pcTextBottomPadding = 30;
const mobileTextBottomPadding = 80;
const headerHeight = 14;
const footerLineHeight = 14;
const footerPadding = 8;
const footerBorder = 1;
const footerHeight = footerLineHeight + footerPadding + footerBorder;

function getBookSettings(): BookSettings {
  const isMobile = window.innerWidth <= 768;
  const rawHeight = isMobile ? window.innerHeight * 0.75 : Math.min(window.innerHeight * 0.85, 800);
  const height = Math.max(400, Math.floor(rawHeight / 40) * 40);
  const width = isMobile ? 350 : Math.floor(height * 0.70);
  const fontSize = isMobile ? 15 : 19;
  const lineHeight = isMobile ? 1.85 : 2.2;
  const textBottomPadding = isMobile ? mobileTextBottomPadding : pcTextBottomPadding;
  const pageInsets = 2 * (pagePadding + pageBorder);
  const textWidth = width - pageInsets - 2 * textHorizontalPadding;
  const textHeight = height - pageInsets - headerHeight - footerHeight - textTopPadding - textBottomPadding;
  const charsPerLine = Math.max(8, Math.floor(textWidth / fontSize) - 1);
  const maxLines = Math.max(1, Math.floor(textHeight / (fontSize * lineHeight)) - 1);

  return { width, height, fontSize, lineHeight, charsPerLine, maxLines, isMobile };
}

// --- 2. Pageコンポーネント (forwardRefの型定義を追加) ---
// 第1引数に ref の型 (HTMLDivElement)、第2引数に Props の型を指定します
const Page = React.forwardRef<HTMLDivElement, PageProps>((props, ref) => {
  const { isMobile } = props;

  let shadowStyle: React.CSSProperties = {};
  if (props.isCover) {
     shadowStyle = { boxShadow: 'inset 15px 0 20px -10px rgba(0, 0, 0, 0.2)' };
  } else if (props.isBackCover) {
     shadowStyle = { boxShadow: 'inset -15px 0 20px -10px rgba(0, 0, 0, 0.2)' };
  } else if (typeof props.number === 'number') {
     if (props.number % 2 !== 0) {
        shadowStyle = { boxShadow: 'inset -30px 0 40px -20px rgba(0, 0, 0, 0.15)' };
     } else {
        shadowStyle = { boxShadow: 'inset 30px 0 40px -20px rgba(0, 0, 0, 0.15)' };
     }
  }

  const textStyle: React.CSSProperties = {
      ...styles.textArea,
      fontSize: props.fontSize ?? 16,
      lineHeight: props.lineHeight ?? 2,
      paddingBottom: isMobile ? mobileTextBottomPadding : pcTextBottomPadding,
  };

  return (
    <div className="page" ref={ref}>
      <div style={{...styles.pageInterior, ...shadowStyle}}>
        <div style={styles.pageContent}>
          <div style={styles.pageHeader}>{props.number}</div>
          
          <div style={textStyle}>
            {props.children}
          </div>
          
          <div style={styles.pageFooter}>{props.title}</div>
        </div>
      </div>
    </div>
  );
});
Page.displayName = 'Page'; // React DevTools用の設定

// --- 3. メインコンポーネント ---
const BookReader3D: React.FC<BookReader3DProps> = ({ title, bodyText, onClose }) => {
  const bookRef = useRef<FlipBookHandle>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const [bookSettings, setBookSettings] = useState(getBookSettings);
  const { width, height, charsPerLine, maxLines, isMobile } = bookSettings;
  const bookKey = `${isMobile}-${width}-${height}-${charsPerLine}-${maxLines}`;

  useEffect(() => {
    const handleResize = () => {
      const next = getBookSettings();
      setBookSettings(current => (
        current.width === next.width && current.height === next.height
        && current.charsPerLine === next.charsPerLine && current.maxLines === next.maxLines
        && current.isMobile === next.isMobile ? current : next
      ));
    };

    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  useEffect(() => {
    const handle = bookRef.current;
    return () => {
      const book = handle?.pageFlip();
      // StrictMode also runs this cleanup while the current book is still mounted.
      if (book && !book.getUI().getWrapper().isConnected) book.destroy();
    };
  }, [bookKey]);

  useEffect(() => {
    const container = containerRef.current;
    if (!isMobile || !container) return;

    let start: Touch | undefined;
    let direction: 'vertical' | 'horizontal' | undefined;
    const reset = () => {
      start = undefined;
      direction = undefined;
    };
    const onStart = (event: TouchEvent) => {
      reset();
      if (event.touches.length === 1) start = event.changedTouches[0];
    };
    const suppress = (event: TouchEvent, touch: Touch) => {
      event.stopPropagation();
      if (event.cancelable) event.preventDefault();
      const book = bookRef.current?.pageFlip();
      if (book) {
        // page-flip 2.0.7 clears its pending touch only in the touchend handler we block.
        book.getUI().touchPoint = null;
        book.userStop({ x: touch.clientX, y: touch.clientY }, true);
      }
    };
    const onMove = (event: TouchEvent) => {
      if (event.touches.length !== 1) reset();
      if (!start) return;

      const touch = Array.from(event.changedTouches).find(item => item.identifier === start?.identifier);
      if (!touch) return;
      if (!direction) {
        const dx = Math.abs(touch.clientX - start.clientX);
        const dy = Math.abs(touch.clientY - start.clientY);
        if (Math.max(dx, dy) > 10) direction = dy > dx ? 'vertical' : 'horizontal';
      }
      if (direction === 'vertical') suppress(event, touch);
    };
    const onEnd = (event: TouchEvent) => {
      const touch = Array.from(event.changedTouches).find(item => item.identifier === start?.identifier);
      if (touch && direction === 'vertical') suppress(event, touch);
      if (touch || event.touches.length === 0) reset();
    };

    const capture = { capture: true, passive: false };
    container.addEventListener('touchstart', onStart, capture);
    container.addEventListener('touchmove', onMove, capture);
    container.addEventListener('touchend', onEnd, capture);
    container.addEventListener('touchcancel', onEnd, capture);
    return () => {
      container.removeEventListener('touchstart', onStart, capture);
      container.removeEventListener('touchmove', onMove, capture);
      container.removeEventListener('touchend', onEnd, capture);
      container.removeEventListener('touchcancel', onEnd, capture);
    };
  }, [isMobile, bookKey]);

  const safeText = bodyText || "本文データがありません。";
  const pages = useMemo(() => paginateBookReader({ text: safeText, charsPerLine, maxLines }), [safeText, charsPerLine, maxLines]);

  return (
    <div style={styles.overlay}>
      <button onClick={onClose} style={styles.closeBtn}>× 閉じる</button>
      
      <div ref={containerRef} style={styles.bookContainer}>
        <FlipBook
          width={width}
          height={height}
          size="fixed"
          minWidth={300}
          maxWidth={1000}
          minHeight={400}
          maxHeight={1533}
          maxShadowOpacity={0.5}
          showCover={true}
          mobileScrollSupport={true}
          className="flip-book"
          ref={bookRef}
          key={bookKey}
        >
          <Page number="" title="" isCover={true} fontSize={bookSettings.fontSize} isMobile={bookSettings.isMobile}>
             <div style={{...styles.pageInterior, ...styles.coverPage}}>
                <div style={styles.coverBorder}>
                  <h2 style={styles.coverTitle}>{title}</h2>
                  <p style={styles.coverText}>ページをめくって<br/>お読みください</p>
                </div>
             </div>
          </Page>

          {pages.map((text, i) => (
             <Page 
                key={i} 
                number={i + 1} 
                title={title}
                fontSize={bookSettings.fontSize}
                lineHeight={bookSettings.lineHeight}
                isMobile={bookSettings.isMobile} 
             >
               {text}
             </Page>
          ))}

          <Page number="" title="" isBackCover={true} fontSize={bookSettings.fontSize} isMobile={bookSettings.isMobile}>
             <div style={{...styles.pageInterior, ...styles.coverPage}}>
                <div style={styles.coverBorder}>
                  <p style={styles.coverText}>読了</p>
                </div>
             </div>
          </Page>
        </FlipBook>
      </div>
    </div>
  );
};

// --- 4. スタイル定義 (Record<string, React.CSSProperties> を適用) ---
const styles: Record<string, React.CSSProperties> = {
  overlay: {
    position: 'fixed', top: 0, left: 0, width: '100vw',
    height: '100dvh', 
    backgroundColor: 'rgba(0,0,0,0.85)', zIndex: 9999,
    display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
    backdropFilter: 'blur(5px)'
  },
  closeBtn: { 
    position: 'absolute', top: '20px', right: '20px',
    padding: '10px 24px', borderRadius: '30px', border: 'none', 
    background: '#fff', cursor: 'pointer', fontWeight: 'bold',
    zIndex: 10000, boxShadow: '0 4px 10px rgba(0,0,0,0.3)'
  },
  bookContainer: {
    display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '20px',
    width: '100%', height: '100%'
  },
  pageInterior: {
    backgroundColor: '#fdfbf7',
    width: '100%',
    height: '100%',
    padding: pagePadding,
    boxSizing: 'border-box',
    border: `${pageBorder}px solid #d7ccc8`,
    color: '#333',
    overflow: 'hidden',
    position: 'relative'
  },
  pageContent: { 
    height: '100%', display: 'flex', flexDirection: 'column', justifyContent: 'space-between' 
  },
  pageHeader: {
    height: headerHeight, lineHeight: `${headerHeight}px`, flexShrink: 0,
    fontSize: '10px', color: '#999', textAlign: 'right', fontFamily: 'serif',
  },
  
  textArea: { 
    flex: 1,
    minHeight: 0, 
    fontFamily: '"Shippori Mincho", "Yu Mincho", serif', 
    textAlign: 'justify', 
    whiteSpace: 'pre-wrap', 
    overflowY: 'hidden',
    paddingTop: textTopPadding,
    paddingLeft: textHorizontalPadding,
    paddingRight: textHorizontalPadding,
    display: 'flex',
    flexDirection: 'column',
    wordBreak: 'break-all',
    boxSizing: 'border-box',
  },
  
  pageFooter: {
    height: footerHeight, lineHeight: `${footerLineHeight}px`, flexShrink: 0, boxSizing: 'border-box',
    fontSize: '10px', color: '#999', textAlign: 'center', borderTop: `${footerBorder}px solid #eee`,
    paddingTop: footerPadding, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
  },
  coverPage: { 
    display: 'flex', flexDirection: 'column', 
    justifyContent: 'center', alignItems: 'center', textAlign: 'center', 
    color: '#1e2a4a', backgroundColor: 'transparent'
  },
  coverBorder: {
    border: 'double 4px #1e2a4a', padding: '30px 20px', width: '80%'
  },
  coverTitle: { 
    fontSize: '22px', fontWeight: 'bold', marginBottom: '20px', fontFamily: '"Shippori Mincho", serif'
  },
  coverText: { 
    fontSize: '14px', lineHeight: '1.8', fontFamily: '"Shippori Mincho", serif'
  }
};

export default BookReader3D;
