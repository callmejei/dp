/* Every function in the hub is a module: { id, title, description, icon, loadUser, Summary, screens }.
   sectionIcons (optional) gives a menu group its icon; closedSections (optional) lists groups that start closed.
   loadUser() returns { username, permissions } from the module's own backend.
   Summary (optional) shows on the home page what is waiting for the user.
   A screen is { path, title, View, section, needs, start, hidden, parent }:
     section  groups screens in the menu       needs   permission required to see it
     start    shows a button on the home page   hidden  opened from another screen, not from the menu
     parent   path of the screen to go back to, when it is not the first part of the path
   A team adds its folder here; HUB_MODULES decides which ones are shown. Modules must not import each other. */
import dataProducts from "./data-products";

export const MODULES = [dataProducts];
