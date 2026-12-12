package main

import (
	"context"
	"database/sql"
	"fmt"
	"log"
	"strings"

	pb "github.com/qdrant/go-client/qdrant"
)

const vectorResultLimit = 10

const publishedTranslationSQL = `(listing.listing_policy = 'show_in_list'
	AND w.is_hq = 1 AND w.body_text_len > 0)`

// Load live listing rules so old Qdrant points and changes to manual groups take effect at search time.
const searchListingSQL = `
SELECT listing.work_id,
       CASE WHEN w.category = 'TRANSLATION' AND NOT COALESCE(` + publishedTranslationSQL + `, FALSE)
            THEN 'hide_alt_edition' ELSE COALESCE(listing.listing_policy, 'show_in_list') END,
       series.canonical_work_id,
       series_work.title, series_work.author_name
FROM work_listing_state listing
LEFT JOIN works w ON w.work_id = listing.work_id
LEFT JOIN work_groups series ON series.group_id = listing.series_group_id
LEFT JOIN works series_work ON series_work.work_id = series.canonical_work_id
UNION ALL
SELECT w.work_id, 'hide_alt_edition', NULL, NULL, NULL
FROM works w
LEFT JOIN work_listing_state listing ON listing.work_id = w.work_id
WHERE w.category = 'TRANSLATION' AND listing.work_id IS NULL`

type searchListing struct {
	excluded                 []*pb.PointId
	byEpisode                map[uint64]uint64
	episodesByRepresentative map[uint64][]*pb.PointId
	representatives          map[uint64]RichSearchHit
}

func loadSearchListing(ctx context.Context) (searchListing, error) {
	listing := searchListing{
		byEpisode:                make(map[uint64]uint64),
		episodesByRepresentative: make(map[uint64][]*pb.PointId),
		representatives:          make(map[uint64]RichSearchHit),
	}
	rows, err := db.QueryContext(ctx, searchListingSQL)
	if err != nil {
		return listing, err
	}
	defer rows.Close()
	for rows.Next() {
		var id uint64
		var policy string
		var seriesID *uint64
		var title, author *string
		if err := rows.Scan(&id, &policy, &seriesID, &title, &author); err != nil {
			return listing, err
		}
		switch policy {
		case "hide_alt_edition":
			listing.excluded = append(listing.excluded, pb.NewIDNum(id))
		case "under_series_parent":
			if seriesID == nil || title == nil {
				listing.excluded = append(listing.excluded, pb.NewIDNum(id))
				continue
			}
			listing.byEpisode[id] = *seriesID
			listing.episodesByRepresentative[*seriesID] = append(listing.episodesByRepresentative[*seriesID], pb.NewIDNum(id))
			representative := RichSearchHit{ID: *seriesID, Title: *title}
			if author != nil {
				representative.Author = *author
			}
			listing.representatives[*seriesID] = representative
		}
	}
	return listing, rows.Err()
}

// Excluding every point from each selected series prevents long series from crowding
// out other results, even when the index only has the old payload format.
func searchDistinct(ctx context.Context, points pb.PointsClient, vector []float32, listing searchListing) ([]*pb.ScoredPoint, error) {
	hits := make([]*pb.ScoredPoint, 0, vectorResultLimit)
	seen := make(map[uint64]bool, vectorResultLimit)
	excluded := listing.excluded
	for len(hits) < vectorResultLimit {
		request := &pb.SearchPoints{
			CollectionName: CollectionName,
			Vector:         vector,
			Limit:          vectorResultLimit,
			WithPayload:    pb.NewWithPayload(true),
		}
		if len(excluded) != 0 {
			request.Filter = &pb.Filter{MustNot: []*pb.Condition{pb.NewHasID(excluded...)}}
		}
		result, err := points.Search(ctx, request)
		if err != nil {
			return nil, err
		}
		previousCount := len(hits)
		for _, point := range result.Result {
			id := point.GetId().GetNum()
			if id == 0 {
				continue
			}
			displayID, isEpisode := listing.byEpisode[id]
			if !isEpisode {
				displayID = id
			}
			if seen[displayID] {
				continue
			}
			seen[displayID] = true
			hits = append(hits, point)
			excluded = append(excluded, pb.NewIDNum(displayID))
			excluded = append(excluded, listing.episodesByRepresentative[displayID]...)
			if len(hits) == vectorResultLimit {
				break
			}
		}
		if len(result.Result) < int(request.Limit) || len(hits) == previousCount {
			break
		}
	}
	return hits, nil
}

const indexWorkColumnsSQL = `
SELECT w.work_id, w.title, COALESCE(w.author_name, ''),
       CASE WHEN w.category = 'TRANSLATION' THEN w.summary_short ELSE w.full_text END,
       CASE WHEN w.category = 'TRANSLATION' THEN '' ELSE
           COALESCE(NULLIF(REGEXP_REPLACE(s300.summary_300, '^[[:space:]　]+|[[:space:]　]+$', ''), ''),
                    representative.summary_300, '') END AS edition_summary,
       COALESCE(listing.listing_policy, 'show_in_list'),
       CASE WHEN listing.listing_policy = 'under_series_parent' THEN COALESCE(series.canonical_work_id, w.work_id)
            ELSE w.work_id END AS display_work_id,
       COALESCE(w.category, '') = 'TRANSLATION'
FROM works w
LEFT JOIN work_listing_state listing ON listing.work_id = w.work_id
LEFT JOIN work_groups series ON series.group_id = listing.series_group_id
LEFT JOIN work_groups edition ON edition.group_id = listing.edition_group_id
LEFT JOIN works representative ON representative.work_id = edition.canonical_work_id
LEFT JOIN works s300 ON s300.work_id = edition.summary_300_source_work_id
WHERE (listing.work_id IS NULL OR listing.listing_policy IN ('show_in_list', 'under_series_parent'))`

const translationIndexSQL = `(` + publishedTranslationSQL + ` AND NULLIF(TRIM(w.summary_short), '') IS NOT NULL)`

const indexWorksSQL = indexWorkColumnsSQL + `
  AND w.full_text_len > ?
  AND (COALESCE(w.category, '') <> 'TRANSLATION' OR ` + translationIndexSQL + `)
  AND w.work_id > ? ORDER BY w.work_id ASC LIMIT 100`

const indexSingleWorkSQL = indexWorkColumnsSQL + `
  AND ((COALESCE(w.category, '') <> 'TRANSLATION' AND w.full_text_len > ?)
       OR (w.category = 'TRANSLATION' AND ` + translationIndexSQL + `))
  AND w.work_id = ?`

type embedWork func(context.Context, string) ([]float32, error)

func indexWork(ctx context.Context, catalog *sql.DB, points pb.PointsClient, embed embedWork, workID uint64) error {
	rows, err := catalog.QueryContext(ctx, indexSingleWorkSQL, MinTextLength, workID)
	if err != nil {
		return err
	}
	defer rows.Close()

	indexedID, failed, err := indexBatch(ctx, points, embed, rows, 0, workID)
	if err != nil {
		return err
	}
	if indexedID != workID {
		return fmt.Errorf("work %d is not eligible for indexing", workID)
	}
	if failed != 0 {
		return fmt.Errorf("work %d could not be indexed", workID)
	}
	return nil
}

func indexWorks(ctx context.Context, points pb.PointsClient) error {
	lastID := uint64(0)
	totalFailed := 0
	for {
		rows, err := db.QueryContext(ctx, indexWorksSQL, MinTextLength, lastID)
		if err != nil {
			return err
		}
		nextID, failed, err := indexBatch(ctx, points, getEmbedding, rows, lastID, 0)
		rows.Close()
		totalFailed += failed
		if err != nil {
			return err
		}
		if nextID == lastID {
			if totalFailed > 0 {
				return fmt.Errorf("%d works could not be indexed", totalFailed)
			}
			return nil
		}
		lastID = nextID
	}
}

func indexBatch(ctx context.Context, points pb.PointsClient, embed embedWork, rows *sql.Rows, lastID, requiredID uint64) (uint64, int, error) {
	failed := 0
	for rows.Next() {
		var id, displayID uint64
		var title, author, body, summary, policy string
		var translation bool
		if err := rows.Scan(&id, &title, &author, &body, &summary, &policy, &displayID, &translation); err != nil {
			return lastID, failed, err
		}
		if requiredID != 0 && id != requiredID {
			return lastID, failed, fmt.Errorf("index query returned work %d for requested work %d", id, requiredID)
		}
		lastID = id
		summary = strings.TrimSpace(summary)
		preview := buildPreview(body, 200)
		input := title + " " + cleanBody(body)
		if summary != "" {
			input = title + " " + buildPreview(summary, 200) + " " + cleanBody(body)
			preview = buildPreview(summary, 200)
		}
		if requiredID != 0 && translation {
			input = title + " " + strings.TrimSpace(body)
		}
		vector, err := embed(ctx, input)
		if err != nil {
			log.Printf("Embed work %d: %v", id, err)
			failed++
			continue
		}
		_, err = points.Upsert(ctx, &pb.UpsertPoints{
			CollectionName: CollectionName,
			Points: []*pb.PointStruct{{
				Id:      pb.NewIDNum(id),
				Vectors: pb.NewVectors(vector...),
				Payload: pb.NewValueMap(map[string]any{
					"title":           title,
					"author":          author,
					"preview":         preview,
					"listing_policy":  policy,
					"display_work_id": int64(displayID),
				}),
			}},
		})
		if err != nil {
			log.Printf("Upsert work %d: %v", id, err)
			failed++
		}
	}
	return lastID, failed, rows.Err()
}
