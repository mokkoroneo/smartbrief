package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"sync"
	"sync/atomic"
	"testing"
	"testing/synctest"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

const adminConflictBody = "setup or indexing already in progress\n"

func adminResponse(mux *http.ServeMux, method, path string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	mux.ServeHTTP(w, httptest.NewRequest(method, path, nil))
	return w
}

func checkAdminResponse(t *testing.T, w *httptest.ResponseRecorder, code int, body string) {
	t.Helper()
	if w.Code != code || w.Body.String() != body {
		t.Errorf("response = %d %q, want %d %q", w.Code, w.Body.String(), code, body)
	}
}

func TestAdminRoutesRejectNonPost(t *testing.T) {
	for _, path := range []string{"/setup", "/index"} {
		for _, method := range []string{http.MethodGet, http.MethodHead, http.MethodPut, http.MethodDelete} {
			t.Run(method+" "+path, func(t *testing.T) {
				synctest.Test(t, func(t *testing.T) {
					var calls atomic.Int32
					job := func(context.Context) error {
						calls.Add(1)
						return nil
					}
					mux := newSearchMux(job, job)
					w := adminResponse(mux, method, path)
					checkAdminResponse(t, w, http.StatusMethodNotAllowed, "method not allowed\n")
					if allow := w.Header().Get("Allow"); allow != http.MethodPost {
						t.Errorf("Allow = %q, want POST", allow)
					}
					synctest.Wait()
					if got := calls.Load(); got != 0 {
						t.Errorf("job calls = %d, want 0", got)
					}
				})
			})
		}
	}
}

func TestAdminSetupResultAndRelease(t *testing.T) {
	for _, tc := range []struct {
		name string
		err  error
		code int
		body string
	}{
		{"success", nil, http.StatusOK, "Setup complete\n"},
		{"already exists", status.Error(codes.AlreadyExists, "collection exists"), http.StatusOK, "Setup complete\n"},
		{"failure", errors.New("collection creation failed"), http.StatusInternalServerError, "setup failed\n"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				var setupCalls int
				var indexCalls atomic.Int32
				mux := newSearchMux(func(context.Context) error {
					setupCalls++
					if setupCalls == 1 {
						return tc.err
					}
					return nil
				}, func(context.Context) error {
					indexCalls.Add(1)
					return nil
				})
				checkAdminResponse(t, adminResponse(mux, http.MethodPost, "/setup"), tc.code, tc.body)
				checkAdminResponse(t, adminResponse(mux, http.MethodPost, "/setup"), http.StatusOK, "Setup complete\n")
				checkAdminResponse(t, adminResponse(mux, http.MethodPost, "/index"), http.StatusOK, "Indexing triggered\n")
				synctest.Wait()
				if got := indexCalls.Load(); setupCalls != 2 || got != 1 {
					t.Errorf("setup calls = %d, index calls = %d, want 2 and 1", setupCalls, got)
				}
			})
		})
	}
}

func TestAdminIndexResultAndRelease(t *testing.T) {
	for _, tc := range []struct {
		name string
		err  error
	}{
		{"success", nil},
		{"failure", errors.New("indexing failed")},
	} {
		t.Run(tc.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				var calls atomic.Int32
				mux := newSearchMux(func(context.Context) error { return nil }, func(context.Context) error {
					calls.Add(1)
					return tc.err
				})
				for range 2 {
					checkAdminResponse(t, adminResponse(mux, http.MethodPost, "/index"), http.StatusOK, "Indexing triggered\n")
					synctest.Wait()
				}
				checkAdminResponse(t, adminResponse(mux, http.MethodPost, "/setup"), http.StatusOK, "Setup complete\n")
				if got := calls.Load(); got != 2 {
					t.Errorf("index calls = %d, want 2", got)
				}
			})
		})
	}
}

func TestAdminRoutesShareGate(t *testing.T) {
	for _, running := range []string{"/setup", "/index"} {
		t.Run(running[1:], func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				release := make(chan struct{})
				unblock := sync.OnceFunc(func() { close(release) })
				defer unblock()
				var calls atomic.Int32
				job := func(path string) func(context.Context) error {
					return func(context.Context) error {
						calls.Add(1)
						if path == running {
							<-release
						}
						return nil
					}
				}
				mux := newSearchMux(job("/setup"), job("/index"))
				first := make(chan *httptest.ResponseRecorder, 1)
				go func() { first <- adminResponse(mux, http.MethodPost, running) }()
				synctest.Wait()
				if running == "/index" {
					select {
					case w := <-first:
						checkAdminResponse(t, w, http.StatusOK, "Indexing triggered\n")
					default:
						t.Fatal("index handler did not respond while the job was running")
					}
				}
				for _, path := range []string{"/setup", "/index"} {
					response := make(chan *httptest.ResponseRecorder, 1)
					go func() { response <- adminResponse(mux, http.MethodPost, path) }()
					synctest.Wait()
					select {
					case w := <-response:
						checkAdminResponse(t, w, http.StatusConflict, adminConflictBody)
					default:
						t.Errorf("POST %s blocked while %s was running", path, running)
					}
				}
				if got := calls.Load(); got != 1 {
					t.Errorf("job calls during contention = %d, want 1", got)
				}
				unblock()
				synctest.Wait()
				if running == "/setup" {
					checkAdminResponse(t, <-first, http.StatusOK, "Setup complete\n")
				}
				checkAdminResponse(t, adminResponse(mux, http.MethodPost, "/setup"), http.StatusOK, "Setup complete\n")
				checkAdminResponse(t, adminResponse(mux, http.MethodPost, "/index"), http.StatusOK, "Indexing triggered\n")
				synctest.Wait()
				if got := calls.Load(); got != 3 {
					t.Errorf("total job calls = %d, want 3", got)
				}
			})
		})
	}
}

func TestAdminIndexAcceptsOnlyOneConcurrentRequest(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		const requests = 16
		release := make(chan struct{})
		defer close(release)
		var calls atomic.Int32
		mux := newSearchMux(func(context.Context) error { return nil }, func(context.Context) error {
			calls.Add(1)
			<-release
			return nil
		})
		start := make(chan struct{})
		responses := make(chan *httptest.ResponseRecorder, requests)
		for range requests {
			go func() {
				<-start
				responses <- adminResponse(mux, http.MethodPost, "/index")
			}()
		}
		close(start)
		synctest.Wait()
		if got := len(responses); got != requests {
			t.Fatalf("completed responses = %d, want %d", got, requests)
		}
		successes := 0
		for range requests {
			w := <-responses
			if w.Code == http.StatusOK {
				successes++
				checkAdminResponse(t, w, http.StatusOK, "Indexing triggered\n")
			} else {
				checkAdminResponse(t, w, http.StatusConflict, adminConflictBody)
			}
		}
		if got := calls.Load(); successes != 1 || got != 1 {
			t.Errorf("successful responses = %d, index calls = %d, want 1 each", successes, got)
		}
	})
}
