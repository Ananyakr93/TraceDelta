package main

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"strconv"
	"sync"
	"syscall"
	"time"

	_ "github.com/jackc/pgx/v5/stdlib"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdk "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"
	_ "modernc.org/sqlite"
)

type cfg struct {
	role, bind, output, run, revision, dsn, inventory, payment, shipping, upstream string
	network, retry, dbFault, pool, cpu, maxConcurrent                              int
}
type spanRow struct {
	RunID      string         `json:"run_id"`
	Revision   string         `json:"revision"`
	TraceID    string         `json:"trace_id"`
	SpanID     string         `json:"span_id"`
	ParentID   string         `json:"parent_id"`
	Service    string         `json:"service"`
	Operation  string         `json:"operation"`
	StartNS    int64          `json:"start_ns"`
	DurationNS int64          `json:"duration_ns"`
	Status     string         `json:"status"`
	Attributes map[string]any `json:"attributes"`
}
type localExporter struct {
	mu     sync.Mutex
	file   *os.File
	c      cfg
	count  int
	failed error
}

func (e *localExporter) ExportSpans(ctx context.Context, spans []sdk.ReadOnlySpan) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.failed != nil {
		return e.failed
	}
	enc := json.NewEncoder(e.file)
	for _, s := range spans {
		if e.count >= 100000 {
			e.failed = errors.New("span cap exceeded")
			return e.failed
		}
		attrs := map[string]any{}
		for _, kv := range s.Attributes() {
			attrs[string(kv.Key)] = kv.Value.AsInterface()
		}
		parent := ""
		if s.Parent().IsValid() {
			parent = s.Parent().SpanID().String()
		}
		row := spanRow{e.c.run, e.c.revision, s.SpanContext().TraceID().String(), s.SpanContext().SpanID().String(), parent, e.c.role, s.Name(), s.StartTime().UnixNano(), s.EndTime().Sub(s.StartTime()).Nanoseconds(), s.Status().Code.String(), attrs}
		if err := enc.Encode(row); err != nil {
			e.failed = err
			return err
		}
		e.count++
	}
	return nil
}
func (e *localExporter) Shutdown(context.Context) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.file.Close()
}

type server struct {
	c      cfg
	db     *sql.DB
	client *http.Client
	tracer trace.Tracer
	gate   chan struct{}
}

func dur(ms int) time.Duration { return time.Duration(ms) * time.Millisecond }
func delay(ctx context.Context, ms int) error {
	if ms <= 0 {
		return nil
	}
	t := time.NewTimer(dur(ms))
	defer t.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-t.C:
		return nil
	}
}
func fail(s trace.Span, e error) {
	if e != nil {
		s.RecordError(e)
		s.SetStatus(codes.Error, e.Error())
	}
}
func jsonReply(w http.ResponseWriter, n int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(n)
	_ = json.NewEncoder(w).Encode(v)
}
func (s *server) span(ctx context.Context, name string, attrs ...attribute.KeyValue) (context.Context, trace.Span) {
	return s.tracer.Start(ctx, name, trace.WithAttributes(attrs...))
}
func (s *server) call(ctx context.Context, name, url string, sku, attempt int) (int, error) {
	ctx, sp := s.span(ctx, "call."+name, attribute.String("td.phase", "branch"), attribute.String("td.target", name), attribute.Int("attempt", attempt))
	defer sp.End()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, fmt.Sprintf("%s/work?sku=%d&attempt=%d", url, sku, attempt), nil)
	if err != nil {
		fail(sp, err)
		return 0, err
	}
	otel.GetTextMapPropagator().Inject(ctx, propagation.HeaderCarrier(req.Header))
	// A synthetic correlation identifier, no customer fields.
	req.Header.Set("X-Request-ID", sp.SpanContext().TraceID().String())
	resp, err := s.client.Do(req)
	if err != nil {
		fail(sp, err)
		return 0, err
	}
	defer resp.Body.Close()
	_, err = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
	sp.SetAttributes(attribute.Int("http.status_code", resp.StatusCode))
	if err == nil && resp.StatusCode >= 400 {
		err = fmt.Errorf("upstream %d", resp.StatusCode)
	}
	fail(sp, err)
	return resp.StatusCode, err
}
func (s *server) branch(ctx context.Context, name, url string, sku int) (err error) {
	ctx, sp := s.span(ctx, "branch."+name, attribute.String("td.phase", "branch"), attribute.String("td.target", name))
	defer sp.End()
	for i := 1; i <= 4; i++ {
		code, e := s.call(ctx, name, url, sku, i)
		if e == nil {
			sp.SetAttributes(attribute.Int("retry.count", i-1))
			return nil
		}
		err = e
		if code != 503 || i == 4 {
			break
		}
		_, back := s.span(ctx, "retry.backoff", attribute.Int("attempt", i))
		e = delay(ctx, 15*i)
		fail(back, e)
		back.End()
		if e != nil {
			err = e
			break
		}
	}
	fail(sp, err)
	return
}
func (s *server) checkout(ctx context.Context, r *http.Request, sku int) error {
	_, p := s.span(ctx, "checkout.prepare", attribute.String("td.phase", "pre"))
	_ = delay(ctx, 1)
	p.End()
	targets := []struct{ name, url string }{{"inventory", s.c.inventory}, {"payment", s.c.payment}, {"shipping", s.c.shipping}}
	var errs [3]error
	if r.URL.Query().Get("mode") == "sequential" {
		for i, t := range targets {
			errs[i] = s.branch(ctx, t.name, t.url, sku)
		}
	} else {
		var wg sync.WaitGroup
		for i, t := range targets {
			wg.Add(1)
			go func(i int, name, url string) { defer wg.Done(); errs[i] = s.branch(ctx, name, url, sku) }(i, t.name, t.url)
		}
		wg.Wait()
	}
	_, p = s.span(ctx, "checkout.finish", attribute.String("td.phase", "post"))
	p.End()
	for _, e := range errs {
		if e != nil {
			return e
		}
	}
	return nil
}
func (s *server) inventory(ctx context.Context, sku int) (int, error) {
	ctx, sp := s.span(ctx, "inventory.pool")
	conn, err := s.db.Conn(ctx)
	fail(sp, err)
	sp.End()
	if err != nil {
		return 503, err
	}
	defer conn.Close()
	// A connection is really held, which can create queueing with MaxOpenConns=1.
	if s.c.pool > 0 {
		_, hold := s.span(ctx, "inventory.connection_hold")
		err = delay(ctx, s.c.pool*25)
		fail(hold, err)
		hold.End()
		if err != nil {
			return 503, err
		}
	}
	ctx, q := s.span(ctx, "inventory.query", attribute.String("db.system", func() string {
		if s.c.dsn != "" {
			return "postgresql"
		}
		return "sqlite"
	}()))
	defer q.End()
	var stock int
	normal := "SELECT stock FROM products WHERE id=?"
	slow := "SELECT stock FROM products WHERE id+0=?"
	if s.c.dsn != "" {
		normal = "SELECT stock FROM products WHERE id=$1"
		slow = "SELECT stock FROM products WHERE id+0=$1"
	}
	query := normal
	repeat := 1
	if s.c.dbFault > 0 {
		query = slow
		repeat = s.c.dbFault * 18
	}
	for i := 0; i < repeat; i++ {
		err = conn.QueryRowContext(ctx, query, sku).Scan(&stock)
		if err != nil {
			break
		}
	}
	if errors.Is(err, sql.ErrNoRows) {
		fail(q, err)
		return 404, err
	}
	if err != nil {
		fail(q, err)
		return 503, err
	}
	q.SetAttributes(attribute.Int("db.query.count", repeat))
	if stock <= 0 {
		return 409, errors.New("unavailable inventory")
	}
	return 200, nil
}
func (s *server) payment(ctx context.Context, attempt int) (int, error) {
	_, p := s.span(ctx, "payment.authorize")
	defer p.End()
	e := delay(ctx, 4)
	if e != nil {
		fail(p, e)
		return 503, e
	}
	if attempt <= s.c.retry {
		e = errors.New("transient test failure")
		fail(p, e)
		return 503, e
	}
	return 200, nil
}
func (s *server) shipping(ctx context.Context, sku int) (int, error) {
	_, p := s.span(ctx, "shipping.calculate")
	defer p.End()
	// Bounded real CPU work, not sleep-based latency.
	start := time.Now()
	limit := dur(s.c.cpu * 36)
	v := sha256.Sum256([]byte(strconv.Itoa(sku)))
	n := 0
	for s.c.cpu > 0 && time.Since(start) < limit {
		for i := 0; i < 256; i++ {
			v = sha256.Sum256(v[:])
			n++
		}
		if ctx.Err() != nil {
			fail(p, ctx.Err())
			return 503, ctx.Err()
		}
	}
	p.SetAttributes(attribute.Int("cpu.hash_iterations", n))
	return 200, delay(ctx, 3)
}
func (s *server) proxy(ctx context.Context, sku, attempt int) (int, error) {
	_, p := s.span(ctx, "proxy.delay")
	e := delay(ctx, s.c.network*45)
	fail(p, e)
	p.End()
	if e != nil {
		return 503, e
	}
	return s.call(ctx, "inventory", s.c.upstream, sku, attempt)
}
func (s *server) handler(w http.ResponseWriter, r *http.Request) {
	if r.Method != "GET" {
		jsonReply(w, 405, map[string]string{"error": "GET required"})
		return
	}
	select {
	case s.gate <- struct{}{}:
		defer func() { <-s.gate }()
	default:
		jsonReply(w, 429, map[string]string{"error": "busy"})
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
	defer cancel()
	ctx = otel.GetTextMapPropagator().Extract(ctx, propagation.HeaderCarrier(r.Header))
	ctx, sp := s.span(ctx, s.c.role+".request", attribute.String("http.route", r.URL.Path))
	defer sp.End()
	sku, e := strconv.Atoi(r.URL.Query().Get("sku"))
	if e != nil || sku < 1 || sku > 100001 {
		fail(sp, errors.New("invalid sku"))
		jsonReply(w, 400, map[string]string{"error": "invalid sku"})
		return
	}
	attempt, _ := strconv.Atoi(r.URL.Query().Get("attempt"))
	if attempt < 1 {
		attempt = 1
	}
	code := 200
	var err error
	switch s.c.role {
	case "checkout":
		err = s.checkout(ctx, r, sku)
		if err != nil {
			code = 502
		}
	case "inventory":
		code, err = s.inventory(ctx, sku)
	case "payment":
		code, err = s.payment(ctx, attempt)
	case "shipping":
		code, err = s.shipping(ctx, sku)
	case "proxy":
		code, err = s.proxy(ctx, sku, attempt)
		if code == 0 {
			code = 502
		}
	}
	sp.SetAttributes(attribute.Int("http.status_code", code))
	fail(sp, err)
	w.Header().Set("X-Trace-ID", sp.SpanContext().TraceID().String())
	jsonReply(w, code, map[string]any{"ok": err == nil, "service": s.c.role})
}
func seedDB(c cfg) (*sql.DB, error) {
	driver, dsn := "sqlite", filepath.Join(c.output, "inventory.sqlite")
	if c.dsn != "" {
		driver, dsn = "pgx", c.dsn
	}
	db, err := sql.Open(driver, dsn)
	if err != nil {
		return nil, err
	}
	success := false
	defer func() {
		if !success {
			db.Close()
		}
	}()
	db.SetMaxOpenConns(8)
	db.SetMaxIdleConns(8)
	if c.pool > 0 {
		db.SetMaxOpenConns(1)
		db.SetMaxIdleConns(1)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	if _, err = db.ExecContext(ctx, "CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY, stock INTEGER NOT NULL)"); err != nil {
		return nil, err
	}
	var count int
	if err = db.QueryRowContext(ctx, "SELECT COUNT(*) FROM products").Scan(&count); err != nil {
		return nil, err
	}
	if count == 0 {
		if driver == "pgx" {
			_, err = db.ExecContext(ctx, "INSERT INTO products SELECT i, 10 FROM generate_series(1,100000) AS i ON CONFLICT DO NOTHING")
		} else {
			_, err = db.ExecContext(ctx, "WITH RECURSIVE seq(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i < 100000) INSERT INTO products SELECT i, 10 FROM seq")
		}
		if err != nil {
			return nil, err
		}
	}
	success = true
	return db, nil
}
func run(c cfg) error {
	if c.maxConcurrent < 1 || c.maxConcurrent > 128 {
		return fmt.Errorf("invalid concurrency")
	}
	for _, n := range []int{c.network, c.retry, c.dbFault, c.pool, c.cpu} {
		if n < 0 || n > 3 {
			return fmt.Errorf("invalid severity")
		}
	}
	if c.role != "checkout" && c.role != "inventory" && c.role != "payment" && c.role != "shipping" && c.role != "proxy" {
		return fmt.Errorf("unknown role")
	}
	if err := os.MkdirAll(c.output, 0700); err != nil {
		return err
	}
	f, err := os.OpenFile(filepath.Join(c.output, c.role+".jsonl"), os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	exp := &localExporter{file: f, c: c}
	opts := []sdk.TracerProviderOption{sdk.WithSyncer(exp), sdk.WithResource(resource.NewSchemaless(attribute.String("service.name", c.role))), sdk.WithSampler(sdk.AlwaysSample())}
	if os.Getenv("OTEL_EXPORTER_OTLP_ENDPOINT") != "" {
		otlp, err := otlptracehttp.New(context.Background())
		if err != nil {
			f.Close()
			return err
		}
		opts = append(opts, sdk.WithBatcher(otlp, sdk.WithMaxQueueSize(2048)))
	}
	tp := sdk.NewTracerProvider(opts...)
	defer func() {
		ctx, cn := context.WithTimeout(context.Background(), 3*time.Second)
		defer cn()
		_ = tp.Shutdown(ctx)
	}()
	otel.SetTextMapPropagator(propagation.TraceContext{})
	s := &server{c: c, tracer: tp.Tracer("tracedelta.fixture"), gate: make(chan struct{}, c.maxConcurrent), client: &http.Client{Timeout: 2500 * time.Millisecond, Transport: &http.Transport{MaxIdleConns: 64, MaxIdleConnsPerHost: 16, MaxConnsPerHost: 32, IdleConnTimeout: 30 * time.Second}}}
	defer s.client.CloseIdleConnections()
	if c.role == "inventory" {
		s.db, err = seedDB(c)
		if err != nil {
			return err
		}
		defer s.db.Close()
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/work", s.handler)
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		jsonReply(w, 200, map[string]any{"ok": true, "role": c.role})
	})
	mux.HandleFunc("/metrics", func(w http.ResponseWriter, r *http.Request) {
		var m runtime.MemStats
		runtime.ReadMemStats(&m)
		exp.mu.Lock()
		spanCount := exp.count
		exp.mu.Unlock()
		out := map[string]any{"heap_bytes": m.HeapAlloc, "goroutines": runtime.NumGoroutine(), "span_count": spanCount}
		if s.db != nil {
			st := s.db.Stats()
			out["db_wait_count"] = st.WaitCount
			out["db_wait_ms"] = float64(st.WaitDuration.Nanoseconds()) / 1e6
			out["db_in_use"] = st.InUse
		}
		jsonReply(w, 200, out)
	})
	httpSrv := &http.Server{Addr: c.bind, Handler: mux, ReadHeaderTimeout: 2 * time.Second, ReadTimeout: 4 * time.Second, WriteTimeout: 4 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 8192}
	sig, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	done := make(chan error, 1)
	go func() { done <- httpSrv.ListenAndServe() }()
	slog.Info("fixture ready", "role", c.role, "address", c.bind)
	select {
	case err := <-done:
		if !errors.Is(err, http.ErrServerClosed) {
			return err
		}
	case <-sig.Done():
		ctx, cn := context.WithTimeout(context.Background(), 4*time.Second)
		defer cn()
		return httpSrv.Shutdown(ctx)
	}
	return nil
}
func main() {
	var c cfg
	flag.StringVar(&c.role, "role", "checkout", "allowlisted role")
	flag.StringVar(&c.bind, "bind", "127.0.0.1:8080", "listen address")
	flag.StringVar(&c.output, "output", "data", "trace directory")
	flag.StringVar(&c.run, "run", "manual", "run identifier")
	flag.StringVar(&c.revision, "revision", "local", "software revision")
	flag.StringVar(&c.dsn, "dsn", os.Getenv("TD_PG_DSN"), "optional PostgreSQL DSN")
	flag.StringVar(&c.inventory, "inventory", "http://127.0.0.1:8081", "fixture only")
	flag.StringVar(&c.payment, "payment", "http://127.0.0.1:8082", "fixture only")
	flag.StringVar(&c.shipping, "shipping", "http://127.0.0.1:8083", "fixture only")
	flag.StringVar(&c.upstream, "upstream", "http://127.0.0.1:8084", "fixture only")
	flag.IntVar(&c.network, "network", 0, "proxy delay severity")
	flag.IntVar(&c.retry, "retry", 0, "retry severity")
	flag.IntVar(&c.dbFault, "db-fault", 0, "query regression severity")
	flag.IntVar(&c.pool, "pool", 0, "pool saturation severity")
	flag.IntVar(&c.cpu, "cpu", 0, "CPU work severity")
	flag.IntVar(&c.maxConcurrent, "concurrency", 32, "max concurrent requests")
	flag.Parse()
	runtime.GOMAXPROCS(2)
	if err := run(c); err != nil {
		slog.Error("fixture failed", "error", err)
		os.Exit(1)
	}
}
