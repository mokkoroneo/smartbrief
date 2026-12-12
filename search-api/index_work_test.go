package main

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"io"
	"reflect"
	"strings"
	"testing"

	pb "github.com/qdrant/go-client/qdrant"
	"google.golang.org/grpc"
)

type indexTestCatalog struct {
	t   *testing.T
	row []driver.Value
}

func (c indexTestCatalog) Connect(context.Context) (driver.Conn, error) { return c, nil }
func (c indexTestCatalog) Driver() driver.Driver                        { return nil }
func (c indexTestCatalog) Close() error                                 { return nil }
func (c indexTestCatalog) Prepare(string) (driver.Stmt, error) {
	c.t.Fatal("unexpected Prepare")
	return nil, nil
}
func (c indexTestCatalog) Begin() (driver.Tx, error) {
	c.t.Fatal("unexpected Begin")
	return nil, nil
}
func (c indexTestCatalog) QueryContext(_ context.Context, query string, args []driver.NamedValue) (driver.Rows, error) {
	if query != indexSingleWorkSQL || len(args) != 2 ||
		args[0].Value != int64(MinTextLength) || args[1].Value != int64(67142) {
		c.t.Fatalf("unexpected query or arguments: %s, %v", query, args)
	}
	return &indexTestRows{row: c.row}, nil
}

type indexTestRows struct{ row []driver.Value }

func (r *indexTestRows) Close() error { return nil }
func (r *indexTestRows) Columns() []string {
	return []string{"id", "title", "author", "body", "summary", "policy", "display_id", "translation"}
}
func (r *indexTestRows) Next(dst []driver.Value) error {
	if r.row == nil {
		return io.EOF
	}
	copy(dst, r.row)
	r.row = nil
	return nil
}

type indexTestPoints struct {
	pb.PointsClient
	requests []*pb.UpsertPoints
}

func (p *indexTestPoints) Upsert(_ context.Context, req *pb.UpsertPoints, _ ...grpc.CallOption) (*pb.PointsOperationResponse, error) {
	p.requests = append(p.requests, req)
	return &pb.PointsOperationResponse{}, nil
}

func TestIndexWorkTranslation(t *testing.T) {
	row := []driver.Value{int64(67142), "鼻", "ゴーゴリ", "  公開《短》要約  ", "", "show_in_list", int64(67142), true}
	catalog := sql.OpenDB(indexTestCatalog{t: t, row: row})
	defer catalog.Close()
	points := &indexTestPoints{}
	var inputs []string
	embed := func(_ context.Context, input string) ([]float32, error) {
		inputs = append(inputs, input)
		return []float32{0.5}, nil
	}
	if err := indexWork(context.Background(), catalog, points, embed, 67142); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(inputs, []string{"鼻 公開《短》要約"}) || len(points.requests) != 1 {
		t.Fatalf("inputs=%q, upserts=%d", inputs, len(points.requests))
	}
	req := points.requests[0]
	if req.CollectionName != CollectionName || len(req.Points) != 1 || req.Points[0].Id.GetNum() != 67142 {
		t.Fatalf("unexpected upsert: %v", req)
	}
	want := pb.NewValueMap(map[string]any{
		"title": "鼻", "author": "ゴーゴリ", "preview": "公開要約",
		"listing_policy": "show_in_list", "display_work_id": int64(67142),
	})
	if !reflect.DeepEqual(req.Points[0].Payload, want) {
		t.Fatalf("unexpected payload: %v", req.Points[0].Payload)
	}
}

func TestIndexWorkIneligibleOrWrongRowHasNoSideEffects(t *testing.T) {
	for _, test := range []struct {
		name string
		row  []driver.Value
		want string
	}{
		{"ineligible", nil, "not eligible"},
		{"id mismatch", []driver.Value{int64(67141), "題", "", "要約", "", "show_in_list", int64(67141), true}, "requested work 67142"},
	} {
		t.Run(test.name, func(t *testing.T) {
			catalog := sql.OpenDB(indexTestCatalog{t: t, row: test.row})
			defer catalog.Close()
			points := &indexTestPoints{}
			embed := func(context.Context, string) ([]float32, error) {
				t.Fatal("unexpected embedding")
				return nil, nil
			}
			err := indexWork(context.Background(), catalog, points, embed, 67142)
			if err == nil || !strings.Contains(err.Error(), test.want) || len(points.requests) != 0 {
				t.Fatalf("err=%v, upserts=%d", err, len(points.requests))
			}
		})
	}
}
