package main

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"net/netip"
	"os"
	"strings"
	"time"

	pb "github.com/qdrant/go-client/qdrant"
)

func startInternalSearchAPI() error {
	path := os.Getenv("WIKISOURCE_SEARCH_TOKEN_FILE")
	if path == "" {
		return nil
	}
	data, err := os.ReadFile(path)
	token := strings.TrimSpace(string(data))
	if err != nil || len(token) < 32 {
		return errors.New("invalid internal search authentication configuration")
	}
	address, err := internalSearchAddress(os.Getenv("WIKISOURCE_SEARCH_BIND_IP"))
	if err != nil {
		return err
	}
	listener, err := net.Listen("tcp4", address)
	if err != nil {
		return errors.New("could not start internal search listener")
	}
	var index func(context.Context, uint64) error
	if os.Getenv("WIKISOURCE_ENABLE_INDEX_WRITE") == "1" {
		index = indexInternalWork
	}
	server := &http.Server{
		Handler:           internalSearchHandler(token, index, vectorSearchInternal),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       10 * time.Second,
		WriteTimeout:      190 * time.Second,
	}
	go func() {
		if err := server.Serve(listener); !errors.Is(err, http.ErrServerClosed) {
			log.Fatal("internal search listener stopped")
		}
	}()
	return nil
}

func internalSearchAddress(value string) (string, error) {
	bindIP, err := netip.ParseAddr(value)
	if err != nil || !bindIP.Is4() || !bindIP.IsPrivate() {
		return "", errors.New("internal search listener requires a private IPv4 address")
	}
	return net.JoinHostPort(bindIP.String(), "8082"), nil
}

func internalSearchHandler(token string, index func(context.Context, uint64) error, search func(context.Context, string) ([]uint64, error)) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/internal/index-work", func(w http.ResponseWriter, r *http.Request) {
		var id uint64
		if !readInternalField(w, r, "work_id", &id) || id == 0 || id > 1<<31-1 {
			http.Error(w, "invalid work_id", http.StatusBadRequest)
			return
		}
		if index == nil {
			http.Error(w, "index writes disabled", http.StatusServiceUnavailable)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 3*time.Minute)
		defer cancel()
		if err := index(ctx, id); err != nil {
			http.Error(w, "index failed", http.StatusInternalServerError)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	})
	mux.HandleFunc("/internal/vector-search", func(w http.ResponseWriter, r *http.Request) {
		var query string
		if !readInternalField(w, r, "query", &query) || strings.TrimSpace(query) == "" {
			http.Error(w, "invalid query", http.StatusBadRequest)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 120*time.Second)
		defer cancel()
		ids, err := search(ctx, query)
		if err != nil {
			http.Error(w, "search failed", http.StatusInternalServerError)
			return
		}
		type hit struct {
			WorkID uint64 `json:"work_id"`
			Rank   int    `json:"rank"`
		}
		results := make([]hit, 0, 10)
		for i, id := range ids {
			if i == 10 {
				break
			}
			results = append(results, hit{WorkID: id, Rank: i + 1})
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(struct {
			Count   int   `json:"count"`
			Results []hit `json:"results"`
		}{Count: len(results), Results: results})
	})
	expected := []byte("Bearer " + token)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), expected) != 1 {
			http.Error(w, "unauthorized", http.StatusUnauthorized)
			return
		}
		if r.Method != http.MethodPost {
			w.Header().Set("Allow", http.MethodPost)
			http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
			return
		}
		mux.ServeHTTP(w, r)
	})
}

func readInternalField(w http.ResponseWriter, r *http.Request, field string, value any) bool {
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 8192))
	open, err := decoder.Token()
	if err != nil || open != json.Delim('{') {
		return false
	}
	key, err := decoder.Token()
	if err != nil || key != field || decoder.Decode(value) != nil {
		return false
	}
	close, err := decoder.Token()
	if err != nil || close != json.Delim('}') {
		return false
	}
	_, err = decoder.Token()
	return err == io.EOF
}

func indexInternalWork(ctx context.Context, id uint64) error {
	_, conn, err := newQdrantClient()
	if err != nil {
		return err
	}
	defer conn.Close()
	return indexWork(ctx, db, pb.NewPointsClient(conn), getEmbedding, id)
}

func vectorSearchInternal(ctx context.Context, query string) ([]uint64, error) {
	vec, err := getEmbedding(ctx, query)
	if err != nil {
		return nil, err
	}
	_, conn, err := newQdrantClient()
	if err != nil {
		return nil, err
	}
	defer conn.Close()
	listing, err := loadSearchListing(ctx)
	if err != nil {
		return nil, err
	}
	hits, err := searchDistinct(ctx, pb.NewPointsClient(conn), vec, listing)
	if err != nil {
		return nil, err
	}
	ids := make([]uint64, 0, len(hits))
	for _, hit := range hits {
		id := hit.GetId().GetNum()
		if displayID, isEpisode := listing.byEpisode[id]; isEpisode {
			id = displayID
		}
		ids = append(ids, id)
	}
	return ids, nil
}
