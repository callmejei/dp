import Access from "./Access";
import { dps } from "./api";
import Approvals from "./Approvals";
import { Asset, Assets } from "./Assets";
import { Catalog } from "./Catalog";
import Changes from "./Changes";
import Create from "./Create";
import Glossary from "./Definitions";
import { Marketplace, MarketplaceProduct } from "./Marketplace";
import { Product } from "./Product";
import Settings from "./Settings";
import Waiting from "./Waiting";

const MARKET = "Marketplace", ADMIN = "Administration";

export default {
  id: "data-products",
  title: "Data Products",
  description: "Create, approve and find governed data products.",
  icon: "db",
  sectionIcons: { [MARKET]: "store", [ADMIN]: "shield" },
  closedSections: [ADMIN],
  loadUser: () => dps.get("/me"),
  Summary: Waiting,
  screens: [
    { path: "catalog", title: "Data product catalog", View: Catalog, needs: "catalog.read", start: true },
    { path: "catalog/:id", title: "Data product", View: Product, hidden: true, needs: "catalog.read" },
    { path: "create", title: "Create data product", View: Create, needs: "product.edit", start: true },
    { path: "create/:id", title: "New data product", View: Product, hidden: true, needs: "product.edit" },
    { path: "approvals", title: "Approvals", View: Approvals, needs: "approval.decide" },
    { path: "marketplace", title: MARKET, View: Marketplace, section: MARKET, start: true },
    { path: "marketplace/:slug", title: "Product", View: MarketplaceProduct, hidden: true },
    { path: "access", title: "My access requests", View: Access, hidden: true, parent: "marketplace" },
    { path: "assets", title: "Tables", View: Assets, section: ADMIN, needs: "catalog.read" },
    { path: "assets/:id", title: "Table", View: Asset, hidden: true, needs: "catalog.read" },
    { path: "changes", title: "Table changes", View: Changes, hidden: true, parent: "assets", needs: "catalog.read" },
    { path: "glossary", title: "Glossary and metrics", View: Glossary, section: ADMIN, needs: "catalog.read" },
    { path: "settings", title: "Settings", View: Settings, section: ADMIN, needs: "audit.read" },
  ],
};
