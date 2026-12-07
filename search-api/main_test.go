package main

import (
	"context"
	"slices"
	"strings"
	"testing"
	"unicode/utf8"

	pb "github.com/qdrant/go-client/qdrant"
	"google.golang.org/grpc"
)

func TestBuildPreview(t *testing.T) {
	exact := strings.Repeat("あ", 200)
	prefix := strings.Repeat("漢", 199) + "😀"

	tests := []struct {
		name     string
		body     string
		maxRunes int
		want     string
	}{
		{name: "empty", maxRunes: 200},
		{name: "whitespace and annotations", body: " \t\n《るび》［＃注記］ ", maxRunes: 200},
		{
			name:     "short text with annotations",
			body:     "吾輩《わがはい》は 猫である。［＃改行］\n名前はまだ無い。",
			maxRunes: 200,
			want:     "吾輩は猫である。名前はまだ無い。",
		},
		{name: "exact rune limit", body: exact, maxRunes: 200, want: exact},
		{name: "emoji at rune limit", body: prefix + "余剰テキスト", maxRunes: 200, want: prefix},
		{name: "zero limit", body: "吾輩は猫である。", maxRunes: 0},
		{name: "negative limit", body: "吾輩は猫である。", maxRunes: -1},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := buildPreview(tt.body, tt.maxRunes)
			if got != tt.want {
				t.Errorf("buildPreview() = %q, want %q", got, tt.want)
			}
			if !utf8.ValidString(got) {
				t.Errorf("buildPreview() returned invalid UTF-8: %q", got)
			}
			if count, wantCount := utf8.RuneCountInString(got), utf8.RuneCountInString(tt.want); count != wantCount {
				t.Errorf("buildPreview() returned %d runes, want %d", count, wantCount)
			}
		})
	}
}

type rankedPoints struct {
	pb.PointsClient
	ids   []uint64
	calls int
}

func (p *rankedPoints) Search(_ context.Context, req *pb.SearchPoints, _ ...grpc.CallOption) (*pb.SearchResponse, error) {
	p.calls++
	excluded := make(map[uint64]bool)
	for _, condition := range req.GetFilter().GetMustNot() {
		for _, id := range condition.GetHasId().GetHasId() {
			excluded[id.GetNum()] = true
		}
	}
	result := &pb.SearchResponse{}
	for _, id := range p.ids {
		if !excluded[id] {
			result.Result = append(result.Result, &pb.ScoredPoint{Id: pb.NewIDNum(id)})
		}
		if len(result.Result) == int(req.Limit) {
			break
		}
	}
	return result, nil
}

func TestSearchDistinctRefillsAfterSeriesHitsAndExcludesOldEditionPoints(t *testing.T) {
	seriesID := uint64(100)
	listing := searchListing{
		excluded:                 []*pb.PointId{pb.NewIDNum(200)},
		byEpisode:                make(map[uint64]uint64),
		episodesByRepresentative: make(map[uint64][]*pb.PointId),
	}
	points := &rankedPoints{ids: []uint64{200}}
	for id := uint64(101); id <= 120; id++ {
		listing.byEpisode[id] = seriesID
		listing.episodesByRepresentative[seriesID] = append(listing.episodesByRepresentative[seriesID], pb.NewIDNum(id))
		points.ids = append(points.ids, id)
	}
	points.ids = append(points.ids, 100, 201, 202, 203, 204, 205, 206, 207, 208, 209, 210)
	hits, err := searchDistinct(context.Background(), points, nil, listing)
	if err != nil {
		t.Fatal(err)
	}
	var got []uint64
	for _, hit := range hits {
		got = append(got, hit.GetId().GetNum())
	}
	want := []uint64{101, 201, 202, 203, 204, 205, 206, 207, 208, 209}
	if !slices.Equal(got, want) || points.calls != 2 {
		t.Fatalf("got IDs %v in %d calls, want %v in 2 calls", got, points.calls, want)
	}
}
