# AWS Architecture Icons

These SVG assets come from the official AWS Architecture Icons package dated
July 31, 2026. The original artwork and service colors are retained.

- Source: <https://aws.amazon.com/architecture/icons/>
- Package: <https://d1.awsstatic.com/onedam/marketing-channels/website/public/shared/architecture-icon-release/Icon-package_07312026.5846e92413caa21490223536cc97f1269e44fa92.zip>
- AWS site terms: <https://aws.amazon.com/terms/>

AWS service names and icons belong to Amazon Web Services. Runtime, Gateway,
and Policy use the Amazon Bedrock AgentCore service icon, with their component
names written explicitly. Strands Box, agents, and the browser are application
elements, not AWS services. `subnet.svg` is the official **public subnet** group
icon, matching the web deployment script.

Run `python3 scripts/render_architecture.py` from the repository root to rebuild
`docs/architecture.svg`. The Python standard-library renderer embeds the icons,
so the diagram works as a standalone SVG and as a GitHub README image without
external image requests, JavaScript, or fonts loaded from a CDN.
