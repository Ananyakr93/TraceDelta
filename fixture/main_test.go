package main

import (
	"context"
	"go.opentelemetry.io/otel/trace/noop"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestDelayCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if delay(ctx, 100) == nil {
		t.Fatal("expected canceled")
	}
}
func TestPaymentTransient(t *testing.T) {
	s := server{c: cfg{retry: 2}, tracer: noop.NewTracerProvider().Tracer("test")}
	status, e := s.payment(context.Background(), 1)
	if status != 503 || e == nil {
		t.Fatal("expected failure")
	}
	status, e = s.payment(context.Background(), 3)
	if status != 200 || e != nil {
		t.Fatal("expected success")
	}
}
func TestInventory(t *testing.T) {
	c := cfg{output: t.TempDir()}
	db, e := seedDB(c)
	if e != nil {
		t.Fatal(e)
	}
	defer db.Close()
	s := server{c: c, db: db, tracer: noop.NewTracerProvider().Tracer("test")}
	code, e := s.inventory(context.Background(), 9)
	if code != 200 || e != nil {
		t.Fatal(code, e)
	}
	code, e = s.inventory(context.Background(), 100001)
	if code != 404 || e == nil {
		t.Fatal(code, e)
	}
}
func TestHandlerInvalid(t *testing.T) {
	s := server{c: cfg{role: "payment"}, tracer: noop.NewTracerProvider().Tracer("test"), gate: make(chan struct{}, 1)}
	w := httptest.NewRecorder()
	r := httptest.NewRequest(http.MethodGet, "/work?sku=-1", nil)
	s.handler(w, r)
	if w.Code != 400 {
		t.Fatal(w.Code)
	}
}
func TestBranchRetry(t *testing.T) {
	count := 0
	h := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		count++
		if count < 3 {
			w.WriteHeader(503)
			return
		}
		w.WriteHeader(200)
	}))
	defer h.Close()
	s := server{client: &http.Client{Timeout: time.Second}, tracer: noop.NewTracerProvider().Tracer("test")}
	if e := s.branch(context.Background(), "payment", h.URL, 1); e != nil || count != 3 {
		t.Fatal(count, e)
	}
}
