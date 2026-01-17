
import google.generativeai as genai

genai.configure(api_key="AIzaSyCHygQlINGRVOZs_ZyQkNnNiC-CX--7Gq0")


def ask_gemini(prompt):
    model = genai.GenerativeModel("gemini-2.5-flash-lite")
    response = model.generate_content(prompt)
    return response.text
