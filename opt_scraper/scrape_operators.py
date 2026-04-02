import json
import os
from playwright.sync_api import sync_playwright

def sanitize_text(text):
    """Replaces smart quotes and dashes with standard ASCII equivalents."""
    return text.replace('\u201c', '"').replace('\u201d', '"') \
               .replace('\u2018', "'").replace('\u2019', "'") \
               .replace('\u2013', '-').replace('\u2014', '-')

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
        print("3. Navigate strictly to the Operators detailed descriptions page.")
        print("4. Scroll through the page a bit to ensure the operators are loaded.")
        print("5. When ready, come back to this terminal and press Enter.")
        
        page.goto("https://platform.worldquantbrain.com/learn/operators")
        
        input("\nPress ENTER when you are on the Operators Documentation page... ")
        
        print("\nExtracting operators from the page text...")
        
        # Grab all visible text on the page and split it into clean lines
        all_text = page.locator("body").inner_text()
        lines = [line.strip() for line in all_text.split('\n') if line.strip()]
        
        operators = []
        
        # Parse the text sequentially based on the visual layout
        for i, line in enumerate(lines):
            # We know every description ends with a "Show more" button
            if line == "Show more":
                
                # The description is usually the line immediately preceding "Show more"
                description = sanitize_text(lines[i-1])
                
                # The signature (e.g., "abs(x)") is usually 2 or 3 lines above the description.
                # We can search backwards to find the first line containing parentheses.
                signature = None
                for j in range(i-2, max(-1, i-6), -1):
                    if "(" in lines[j] and ")" in lines[j]:
                        signature = sanitize_text(lines[j])
                        break
                
                if signature:
                    operators.append({
                        "signature": signature,
                        "description": description
                    })

        if operators:
            output_file = os.path.join(os.path.dirname(__file__), "operators.json")
            # ensure_ascii=False prevents other characters from becoming \uXXXX
            with open(output_file, "w", encoding="utf-8") as f:
                json.dump({"operators": operators}, f, indent=4, ensure_ascii=False)
            print(f"\nSUCCESS! Scraped {len(operators)} operators and saved to '{output_file}'.")
        else:
            print("\nFAILED: Could not parse operators from the text. The UI text layout might have changed.")

        browser.close()

if __name__ == "__main__":
    scrape_operators()