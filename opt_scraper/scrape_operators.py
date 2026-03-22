import json
import time
import os
from playwright.sync_api import sync_playwright

def scrape_operators():
    print("Starting Playwright (Non-headless so you can log in)...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        # Step 1: User logs in manually
        print("\n--- ACTION REQUIRED ---")
        print("1. A browser window will open to WorldQuant BRAIN login page.")
        print("2. Please log in manually (including 2FA if required).")
        print("3. Navigate strictly to the 'Learn -> Detailed Operator Descriptions' or the API/Operators reference page.")
        print("4. When you are on the page displaying the operators, come back to this terminal and press Enter.")
        
        page.goto("https://brain.worldquant.com/login")
        
        input("\nPress ENTER when you are on the Operators Documentation page... ")
        
        print("\nExtracting operators from the page DOM...")
        # Note: The precise selectors depend heavily on WorldQuant's internal UI changes.
        # Below is a standard extraction loop assuming they are in tables or list items.
        # It looks for common operator names (ts_, group_, etc) or extracts rows.
        
        # A simple fallback pattern matching on text content
        all_text = page.locator("body").inner_text()
        
        # Let's try to grab tables first, which doc pages generally use
        tables = page.locator("table")
        count = tables.count()
        operators = []
        
        if count > 0:
            print(f"Found {count} documentation tables. Parsing...")
            for i in range(count):
                rows = tables.nth(i).locator("tr")
                for j in range(1, rows.count()): # skip header
                    cells = rows.nth(j).locator("td")
                    if cells.count() >= 2:
                        op_name = cells.nth(0).inner_text().strip()
                        op_desc = cells.nth(1).inner_text().strip()
                        
                        # Very basic heuristic: if it looks like a function e.g. "ts_mean(x, d)" or "rank(x)"
                        if "(" in op_name and ")" in op_name:
                            operators.append({
                                "signature": op_name,
                                "description": op_desc
                            })
                            
        else:
            print("No tables found. Assuming list or raw text format. (You may need to inspect the page and update CSS selectors in this script).")
            # You can inject custom JS or querySelector here once you inspect their specific DOM structure.

        if operators:
            output_file = os.path.join(os.path.dirname(__file__), "operators.json")
            with open(output_file, "w", encoding="utf-8") as f:
                json.dump({"operators": operators}, f, indent=4)
            print(f"\nSUCCESS! Scraped {len(operators)} operators and saved to '{output_file}'.")
        else:
            print("\nFAILED: Could not find structured operator tables. The UI might have changed, or you are on the wrong page.")
            print("Please inspect the page DOM and update the `page.locator()` selectors in this script.")

        browser.close()

if __name__ == "__main__":
    scrape_operators()
