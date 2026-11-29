package main

import (
	"strings"
	"testing"
	"unicode/utf8"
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
