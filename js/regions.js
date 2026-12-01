// Regional test servers for the Stats page network test.
//
// Each region needs:
//   id      short key used in the table
//   name    label shown to the user
//   url     a small endpoint to time (ideally an empty 204 or a few bytes)
//   lat/lon where that server physically sits (used for the distance and
//           overhead-factor math, so make these match the real server)
//   noCors  false = normal CORS fetch: the server MUST send
//                   Access-Control-Allow-Origin for our origin (or *),
//                   and non-2xx responses count as failures.
//           true  = "no-cors" fetch: works against any server without CORS
//                   headers, but the response is opaque, so an error page
//                   still counts as a successful round trip.
//
// Endpoints:
// - NE, EU and BR use AWS DynamoDB's regional /ping health check. It returns a
//   tiny body with Access-Control-Allow-Origin: *, so normal CORS mode works.
//   (These replaced gcping.com's Google Cloud servers, which were shut down.)
//   Some networks can't reach Brazilian IP ranges at all; BR then shows as
//   Unreachable, which is a real result for that connection, not a bug.
// - SE uses Vultr's Atlanta ping page, since AWS has no Southeast US region.
//   Vultr sends no CORS header, so it runs in no-cors mode.
// - CN uses AWS's Beijing region health check. Traffic into mainland China
//   often crosses the Great Firewall,
//   so slow, inconsistent or failed samples here are expected and shown as-is.
//   It runs in no-cors mode so a missing CORS header can't hide a real reply.

export const REGIONS = [
    {
        id: "NE",
        name: "US Northeast",
        url: "https://dynamodb.us-east-1.amazonaws.com/ping",
        lat: 39.0438, lon: -77.4874, // AWS us-east-1, Ashburn, VA
        noCors: false,
    },
    {
        id: "SE",
        name: "US Southeast",
        url: "https://ga-us-ping.vultr.com/",
        lat: 33.7490, lon: -84.3880, // Vultr Atlanta, GA
        noCors: true,
    },
    {
        id: "EU",
        name: "Europe",
        url: "https://dynamodb.eu-central-1.amazonaws.com/ping",
        lat: 50.1109, lon: 8.6821, // AWS eu-central-1, Frankfurt, DE
        noCors: false,
    },
    {
        id: "CN",
        name: "China",
        url: "https://dynamodb.cn-north-1.amazonaws.com.cn/ping",
        lat: 39.9042, lon: 116.4074, // AWS cn-north-1, Beijing
        noCors: true,
    },
    {
        id: "BR",
        name: "Brazil",
        url: "https://dynamodb.sa-east-1.amazonaws.com/ping",
        lat: -23.5505, lon: -46.6333, // AWS sa-east-1, São Paulo, BR
        noCors: false,
    },
];
