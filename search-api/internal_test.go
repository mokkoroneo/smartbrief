package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestInternalSearchAddress(t *testing.T) {
	if address, err := internalSearchAddress("10.10.0.3"); err != nil || address != "10.10.0.3:8082" {
		t.Fatalf("unexpected address %q: %v", address, err)
	}
	for _, bind := range []string{"", "0.0.0.0", "::", "127.0.0.1", "8.8.8.8", "localhost", "10.10.0.3:8082"} {
		t.Run(bind, func(t *testing.T) {
			if address, err := internalSearchAddress(bind); err == nil || address != "" {
				t.Fatalf("unexpected address %q: %v", address, err)
			}
		})
	}
}

func TestInternalSearchBoundary(t *testing.T) {
	const auth = "Bearer test-internal-auth"
	var indexed []uint64
	var searches int
	handler := internalSearchHandler("test-internal-auth", func(_ context.Context, id uint64) error {
		indexed = append(indexed, id)
		return nil
	}, func(_ context.Context, query string) ([]uint64, error) {
		searches++
		if query != "summary query" {
			t.Fatalf("unexpected query %q", query)
		}
		return []uint64{67143, 67142}, nil
	})
	for _, path := range []string{"/internal/index-work", "/internal/vector-search"} {
		for _, header := range []string{"", "Bearer wrong"} {
			if got := internalRequest(handler, path, header, `{}`).Code; got != http.StatusUnauthorized {
				t.Fatalf("%s unauthorized status %d", path, got)
			}
		}
	}
	for _, body := range []string{
		`{"work_id":"67143"}`, `{"work_id":0}`, `{"work_id":-1}`, `{"work_id":1.1}`,
		`{"work_id":2147483648}`, `{"work_id":null}`, `{"work_id":1,"work_id":2}`,
		`{"work_id":1,"args":"--all"}`, `{"work_id":[1,2]}`, `{"work_id":1}{}`,
	} {
		if got := internalRequest(handler, "/internal/index-work", auth, body).Code; got != http.StatusBadRequest {
			t.Fatalf("unexpected status %d for %s", got, body)
		}
	}
	if len(indexed) != 0 || searches != 0 {
		t.Fatal("unauthorized or malformed request reached an adapter")
	}
	if got := internalRequest(handler, "/internal/index-work", auth, `{"work_id":67143}`).Code; got != http.StatusNoContent {
		t.Fatalf("single index request status %d", got)
	}
	if len(indexed) != 1 || indexed[0] != 67143 {
		t.Fatalf("unexpected indexed IDs: %v", indexed)
	}
	response := internalRequest(handler, "/internal/vector-search", auth, `{"query":"summary query"}`)
	var result struct {
		Count   int                 `json:"count"`
		Results []map[string]uint64 `json:"results"`
	}
	if response.Code != http.StatusOK || json.Unmarshal(response.Body.Bytes(), &result) != nil ||
		result.Count != 2 || len(result.Results) != 2 || len(result.Results[0]) != 2 ||
		result.Results[0]["work_id"] != 67143 || result.Results[0]["rank"] != 1 || searches != 1 {
		t.Fatalf("unexpected search response %d: %s", response.Code, response.Body)
	}
	readOnly := internalSearchHandler("test-internal-auth", nil, nil)
	if got := internalRequest(readOnly, "/internal/index-work", auth, `{"work_id":67143}`).Code; got != http.StatusServiceUnavailable {
		t.Fatalf("read-only index request status %d", got)
	}
}

func internalRequest(handler http.Handler, path, auth, body string) *httptest.ResponseRecorder {
	request := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
	request.Header.Set("Authorization", auth)
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, request)
	return response
}
