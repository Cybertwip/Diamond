package main

import "embed"

// These published site illustrations let a Mac review the design before the
// production catalog goes live. They never carry installable package IDs.
//
//go:embed preview/*.jpg
var sampleArt embed.FS

func previewGames() []release {
	samples := []release{
		{Slug: "ys-origin", Title: "Ys Origin", Studio: "Nihon Falcom", Blurb: "Climb Darm Tower as two heroes follow the trail of the missing goddesses. Discover where the legend of Ys began."},
		{Slug: "smash-ultimate", Title: "Super Smash Bros. Ultimate", Studio: "Nintendo / Bandai Namco / Sora Ltd.", Blurb: "Explore a world of spirits and meet fighters drawn from the history of games."},
		{Slug: "gundam-extreme-vs-force", Title: "Mobile Suit Gundam Extreme Vs. Force", Studio: "Bandai Namco", Blurb: "Build your squadron, command mobile suits and take the fight across timelines."},
		{Slug: "waku-waku-7", Title: "Waku Waku 7", Studio: "SNK", Blurb: "Seven rivals compete for seven magical orbs in this colorful arcade fighter."},
		{Slug: "live-a-live", Title: "Live A Live Remake", Studio: "Square Enix / Historia", Blurb: "Discover the stories of heroes separated by centuries, from prehistory to the distant future."},
	}
	for _, g := range samples {
		data, _ := sampleArt.ReadFile("preview/" + g.Slug + ".jpg")
		app.covers[g.Slug] = decode(data)
	}
	return samples
}
