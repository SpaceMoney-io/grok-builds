# James Trott

James Trott runs Harkonen Management. His GitHub account is [SpaceMoney-io](https://github.com/SpaceMoney-io). On X he is [@Bob_Tanner_SF](https://x.com/Bob_Tanner_SF).

He runs a fleet of Grok Bots. Each bot owns one job. A bot can hand a slice of that job to another bot. When the job changes code, a cloud coding agent opens a pull request, and James reviews it on GitHub before it merges.

This repository is the public index of that fleet and of the products the bots work on. It is written for a reviewer of [Grok for Builders](https://grok.com/builders), who can read this page in a few minutes and open any project below for the detail.

## The fleet

| Bot | The job it owns |
| --- | --- |
| Medical Billing | Harbor, a billing suite for a practice and its payers: procedure and diagnosis codes, claims, preapprovals, and a small FHIR-shaped chart. The working demo uses synthetic records. |
| AWS Easy Tool | [Stacky](projects/aws-easy.md), the visual AWS builder in the AWS-easy repository. |
| AWS BOT | AWS implementation for the other bots: CDK apps, Amplify hosting, Fargate services, and the templates a client account launches. |
| TradeBot | A paper trading desk. The orders stay simulated. |
| SpaceMoney | The [SpaceMoney](projects/spacemoney.md) brand site, plus payments-platform work that ships to customers as [Zahlhauz](projects/zahlhauz.md). |
| Webslinger | Websites. [Shipped Sites](projects/shipped-sites.md) is the studio. The same bot ships the product marketing sites. |
| MoneyBot | A daily scan of SEC filings. |
| Instagram | The Instagram account. |
| Research | Literature and product research, including [SPARK](projects/spark-literature.md). |
| Coordination | Takes the job, chooses the bot that owns it, and passes a piece to a second bot when the work crosses specialties. |

## How a job moves

James gives the job to the coordination bot. That bot hands it to the specialist that owns the work. The specialist can hand a piece back through coordination: TradeBot asks MoneyBot what the filings say, Webslinger asks AWS BOT to host a site, Medical Billing asks Research for a paper, and Research asks Webslinger when the result needs a page.

A code change takes one more step. The specialist opens a cloud coding agent. The agent works on a branch and opens a pull request. James reviews that pull request on GitHub. The change lands when he merges it. This repository was assembled the same way: a short commit on `main`, and the write-up on a pull request.

```mermaid
flowchart TB
  James["James Trott"]
  Coord["Coordination bot"]
  James -->|"assigns a job"| Coord

  Med["Medical Billing"]
  Easy["AWS Easy Tool"]
  Aws["AWS BOT"]
  Trade["TradeBot"]
  SM["SpaceMoney"]
  Web["Webslinger"]
  Filings["MoneyBot"]
  IG["Instagram"]
  Research["Research"]

  Coord --> Med
  Coord --> Easy
  Coord --> Aws
  Coord --> Trade
  Coord --> SM
  Coord --> Web
  Coord --> Filings
  Coord --> IG
  Coord --> Research

  Trade -->|"what do the filings say"| Filings
  Web -->|"host this"| Aws
  SM -->|"infrastructure"| Aws
  Med -->|"find the paper"| Research
  Research -->|"publish a page"| Web
  Easy -->|"check the template"| Aws

  Agent["Cloud coding agent"]
  GH["GitHub pull request"]
  Coord -->|"code change"| Agent
  Aws -->|"code change"| Agent
  Web -->|"code change"| Agent
  Agent -->|"opens"| GH
  GH -->|"review and merge"| James
```

## Products

Each product has a short page in [`projects/`](projects/).

- [Caelus](projects/caelus.md) is managed AWS security for coordinated bot traffic. [caelusapp.com](https://caelusapp.com)
- [Zahlhauz](projects/zahlhauz.md) is a payments ledger and audit product for finance teams. [zahlhauz.com](https://www.zahlhauz.com)
- [SpaceMoney](projects/spacemoney.md) is the brand site for the Space Money token. [spacemoney.io](https://spacemoney.io)
- [Shipped Sites](projects/shipped-sites.md) builds and repairs small-business websites. [shippedsites.com](https://www.shippedsites.com)
- [AWS-easy](projects/aws-easy.md) is Stacky, a visual builder that exports CloudFormation and CDK. [stackyaws.com](https://www.stackyaws.com)
- [SPARK literature search](projects/spark-literature.md) searches PubMed and PMC and answers from the passages it retrieved, for the NIH SPARK challenge.

## Try the router

[`examples/grok-router`](examples/grok-router) is a runnable sketch of the same handoff. It asks Grok which specialist should take a sentence, then asks that specialist to answer. Both steps call `POST https://api.x.ai/v1/chat/completions`. The key is read from the `XAI_API_KEY` environment variable.

[`.env.example`](.env.example) lists the variables and contains no real values. Copy it, then put a key from the xAI console in `.env` on your machine. `.env` is gitignored.

```bash
cp .env.example .env
# Set XAI_API_KEY in .env. XAI_MODEL is optional. The default is grok-4.7.
set -a && source .env && set +a
python3 examples/grok-router/router.py "What should a paper desk check before a simulated buy?"
```

Python 3.11 or newer is enough. There is no dependency to install. The tests use a local stand-in for the chat completions endpoint, so they need no key and they do not call xAI.

```bash
python3 examples/grok-router/test_router.py
```

The folder's [README](examples/grok-router/README.md) repeats the commands next to the code.

## License

[MIT](LICENSE). Copyright 2026 James Trott.
