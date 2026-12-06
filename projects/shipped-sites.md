# Shipped Sites

[shippedsites.com](https://www.shippedsites.com)

Shipped Sites builds, repairs, and looks after websites for small businesses, and it sets up search so the business can be found. The home page says rankings are not guaranteed: where a page shows up depends on the market, the competitors, and Google.

The public portfolio links to live sites, including Zahlhauz, SpaceMoney, Stacky, and Caelus. Layouts that are samples are labeled as samples.

## The offer

A business can buy one line of work or stack them.

- A new site, in a Launch, Growth, or Commerce scope
- A fix, or a rebuild when the current site cannot be saved, starting from a free look at the public pages
- SEO: technical setup, local search, and the words on the page
- Care after launch: hosting, certificate, edits, and an optional monthly search retainer

Starting prices in US dollars are published on the site. A written proposal confirms the scope and the price. Paid work starts after a deposit. The studio publishes a real, approved price, and the client owns the domain.

## How it is built

A static Astro site in TypeScript. Pages are HTML and CSS, with one small script for the form. There is no application server in this project. Copy, package names, and questions live in one data file. Changing a starting price means changing that number and rebuilding.

The same form is on the home page, the audit page, and the contact page. A public form endpoint is set at build time. With no endpoint configured, the form asks the visitor to email, rather than reporting that a message was sent.

The live host is AWS Amplify at `www.shippedsites.com`. The bare domain forwards to that host. Canonical URLs, the sitemap, and the structured data all use it. Security headers are set on the host. Each page has one main heading, its own title and description, and a canonical link.

The build uses Node 22. The check before launch is a typecheck, the production build, and an HTML pass over titles, canonicals, the sitemap, form fields, and internal links.

## Stack

Astro, TypeScript, AWS Amplify Hosting.
